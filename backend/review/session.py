"""Server-managed, Postgres-backed reviewer authentication sessions (Supabase Auth + MFA and OAuth PKCE)."""

import base64
import hmac
import html
import json
import os
import re
import secrets
import time
from hashlib import sha256
from http.client import HTTPException as HTTPClientError
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request as URLRequest, build_opener
from uuid import UUID

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from psycopg.rows import dict_row
from starlette.requests import ClientDisconnect

from . import auth, crypto, store

router = APIRouter(prefix="/review-auth")
_LOGIN = "__Host-review_login"
_SESSION = "__Host-review_session"
_LIFETIME = 900
_LOGIN_TTL = 300
_MAX_MFA_ATTEMPTS = 5
_MAX_FORM_BYTES = 4096
_TOTP_CODE = re.compile(r"^[0-9]{6}$")
_LOGIN_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
)


def _origin() -> str:
    origin = os.environ.get("REVIEW_WEB_ORIGIN", "").strip()
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.netloc or parsed.username
            or parsed.password or parsed.path or parsed.query or parsed.fragment):
        raise HTTPException(503, "browser_authentication_unavailable")
    return origin


def _endpoint(name: str) -> str:
    value = os.environ.get(name, "").strip()
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.fragment:
        raise HTTPException(503, "browser_authentication_unavailable")
    return value


def _dsn() -> str:
    dsn = os.environ.get("REVIEW_DATABASE_URL", "").strip()
    if not dsn:
        raise HTTPException(503, "browser_authentication_unavailable")
    return dsn


def _connect(*, serializable: bool = False):
    dsn = _dsn()
    try:
        db = psycopg.connect(dsn, row_factory=dict_row, connect_timeout=3)
    except psycopg.Error:
        raise HTTPException(503, "browser_authentication_unavailable") from None
    if serializable:
        db.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
    db.execute("SET LOCAL statement_timeout = '5s'")
    return db


def _client_ip(request: Request) -> str:
    if os.environ.get("REVIEW_TRUST_PROXY_HEADERS") == "1":
        forwarded = request.headers.get("x-forwarded-for", "")
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1][:64]
    return (request.client.host if request.client and request.client.host else "unknown")[:64]


def _rate_limit(scope: str, value: str, limit: int, window_seconds: int) -> None:
    bucket = crypto.sha256_bytes(f"{scope}:{value}")
    try:
        with _connect() as db:
            row = db.execute("""
                INSERT INTO evidence.review_auth_rate_limits (bucket_key, window_start, attempts)
                VALUES (%s, clock_timestamp(), 1)
                ON CONFLICT (bucket_key) DO UPDATE SET
                    window_start = CASE
                        WHEN evidence.review_auth_rate_limits.window_start <= clock_timestamp() - make_interval(secs => %s)
                        THEN clock_timestamp()
                        ELSE evidence.review_auth_rate_limits.window_start
                    END,
                    attempts = CASE
                        WHEN evidence.review_auth_rate_limits.window_start <= clock_timestamp() - make_interval(secs => %s)
                        THEN 1
                        ELSE evidence.review_auth_rate_limits.attempts + 1
                    END
                WHERE evidence.review_auth_rate_limits.window_start <= clock_timestamp() - make_interval(secs => %s)
                   OR evidence.review_auth_rate_limits.attempts < %s
                RETURNING bucket_key
                """, (bucket, window_seconds, window_seconds, window_seconds, limit)).fetchone()
    except psycopg.Error:
        raise HTTPException(503, "browser_authentication_unavailable") from None
    if row is None:
        raise HTTPException(429, "rate_limited", headers={"Retry-After": str(window_seconds)})


def _browser_request(request: Request) -> None:
    origin = request.headers.get("origin")
    expected = _origin()
    if (request.headers.get("x-review-workspace") != "1"
            or (origin is not None and origin != expected)
            or (request.method != "GET" and origin != expected)):
        raise HTTPException(403, "workspace_origin_required")


def _require_same_origin(request: Request) -> str:
    expected = _origin()
    if request.headers.get("origin") != expected:
        raise HTTPException(403, "workspace_origin_required")
    return expected


def _audit_event(action: str, reason: str, actor_id=None, role: str | None = None) -> None:
    try:
        with _connect() as db:
            store.audit(db, actor_id, role, action, reason)
    except (HTTPException, psycopg.Error):
        pass


def _state_aad(state_hash: bytes, kind: str) -> bytes:
    return state_hash + b":" + kind.encode("ascii")


def _session_aad(session_hash: bytes) -> bytes:
    return session_hash + b":session"


def _prune_expired(db) -> None:
    db.execute("DELETE FROM evidence.review_login_state WHERE expires_at <= clock_timestamp() OR consumed_at IS NOT NULL")
    db.execute("DELETE FROM evidence.review_sessions WHERE expires_at <= clock_timestamp()")
    db.execute("DELETE FROM evidence.review_auth_rate_limits WHERE window_start <= clock_timestamp() - interval '1 hour'")


def _create_login_state(db, kind: str, payload: dict, ttl: int = _LOGIN_TTL) -> tuple[str, str]:
    key = crypto.session_key()
    state_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    state_hash = crypto.sha256_bytes(state_token)
    csrf_hash = crypto.sha256_bytes(csrf_token)
    ciphertext = crypto.encrypt_secret(key, json.dumps(payload).encode("utf-8"), _state_aad(state_hash, kind))
    _prune_expired(db)
    db.execute("""
        INSERT INTO evidence.review_login_state
            (state_hash, kind, csrf_hash, payload_ciphertext, expires_at)
        VALUES (%s, %s, %s, %s, clock_timestamp() + make_interval(secs => %s))
        """, (state_hash, kind, csrf_hash, ciphertext, ttl))
    return state_token, csrf_token


def _read_login_state(db, state_token: str, kind: str, *, consume: bool = False,
                      csrf_token: str | None = None, require_csrf: bool = False,
                      increment_attempt: bool = False) -> tuple[dict, str, int] | None:
    if not state_token or not state_token.isascii() or len(state_token) > 128:
        return None
    state_hash = crypto.sha256_bytes(state_token)
    if consume:
        row = db.execute("""
            DELETE FROM evidence.review_login_state
            WHERE state_hash = %s AND kind = %s AND consumed_at IS NULL
              AND expires_at > clock_timestamp()
            RETURNING csrf_hash, payload_ciphertext, attempts
            """, (state_hash, kind)).fetchone()
    elif increment_attempt:
        row = db.execute("""
            UPDATE evidence.review_login_state
            SET attempts = attempts + 1
            WHERE state_hash = %s AND kind = %s AND consumed_at IS NULL
              AND expires_at > clock_timestamp() AND attempts < %s
            RETURNING csrf_hash, payload_ciphertext, attempts
            """, (state_hash, kind, _MAX_MFA_ATTEMPTS)).fetchone()
    else:
        row = db.execute("""
            SELECT csrf_hash, payload_ciphertext, attempts
            FROM evidence.review_login_state
            WHERE state_hash = %s AND kind = %s AND consumed_at IS NULL
              AND expires_at > clock_timestamp()
            """, (state_hash, kind)).fetchone()
    if not row:
        return None
    if require_csrf:
        if not csrf_token or not csrf_token.isascii() or len(csrf_token) > 128:
            return None
        if not hmac.compare_digest(bytes(row["csrf_hash"]), crypto.sha256_bytes(csrf_token)):
            return None
    key = crypto.session_key()
    try:
        plaintext = crypto.decrypt_secret(key, bytes(row["payload_ciphertext"]), _state_aad(state_hash, kind))
        data = json.loads(plaintext.decode("utf-8"))
        if not isinstance(data, dict):
            return None
    except (ValueError, UnicodeDecodeError):
        return None
    return data, state_token, int(row["attempts"])


def _delete_login_state(db, state_token: str) -> None:
    if state_token and state_token.isascii() and len(state_token) <= 128:
        db.execute("DELETE FROM evidence.review_login_state WHERE state_hash = %s",
                   (crypto.sha256_bytes(state_token),))


def _create_session(db, identity: auth.AuthIdentity, token: str, actor_id: UUID) -> tuple[str, int]:
    key = crypto.session_key()
    now = time.time()
    max_age = min(_LIFETIME, max(1, int(identity.expires_at - now)))
    cookie_token = secrets.token_urlsafe(32)
    session_hash = crypto.sha256_bytes(cookie_token)
    ciphertext = crypto.encrypt_secret(key, token.encode("utf-8"), _session_aad(session_hash))
    _prune_expired(db)
    db.execute("""
        INSERT INTO evidence.review_sessions
            (session_hash, actor_id, subject, auth_session_id, token_ciphertext, expires_at)
        VALUES (%s, %s, %s, %s, %s, clock_timestamp() + make_interval(secs => %s))
        """, (session_hash, actor_id, identity.subject, identity.auth_session_id, ciphertext, max_age))
    return cookie_token, max_age


def _load_session_token(cookie_value: str) -> str | None:
    if not cookie_value or not cookie_value.isascii() or len(cookie_value) > 128:
        return None
    session_hash = crypto.sha256_bytes(cookie_value)
    key = crypto.session_key()
    with _connect() as db:
        row = db.execute("""
            SELECT s.token_ciphertext, s.auth_session_id
            FROM evidence.review_sessions s
            WHERE s.session_hash = %s
              AND s.revoked_at IS NULL
              AND s.expires_at > clock_timestamp()
              AND (s.auth_session_id IS NULL OR NOT EXISTS (
                  SELECT 1 FROM evidence.review_revoked_sessions r
                  WHERE r.auth_session_id = s.auth_session_id
              ))
            """, (session_hash,)).fetchone()
    if not row:
        return None
    try:
        return crypto.decrypt_secret(key, bytes(row["token_ciphertext"]), _session_aad(session_hash)).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def _revoke_session_cookie(cookie_value: str, *, scope: str = "local") -> tuple[str | None, UUID | None]:
    if not cookie_value or not cookie_value.isascii() or len(cookie_value) > 128:
        return None, None
    session_hash = crypto.sha256_bytes(cookie_value)
    token = None
    actor_id = None
    with _connect() as db:
        row = db.execute("""
            UPDATE evidence.review_sessions
            SET revoked_at = clock_timestamp()
            WHERE session_hash = %s AND revoked_at IS NULL
            RETURNING actor_id, subject, auth_session_id, token_ciphertext
            """, (session_hash,)).fetchone()
        if not row:
            return None, None
        actor_id = row["actor_id"]
        if row["auth_session_id"] is not None:
            db.execute("""
                INSERT INTO evidence.review_revoked_sessions (auth_session_id, subject, reason)
                VALUES (%s, %s, %s)
                ON CONFLICT (auth_session_id) DO NOTHING
                """, (row["auth_session_id"], row["subject"], "logout"))
        if scope == "global":
            others = db.execute("""
                UPDATE evidence.review_sessions
                SET revoked_at = clock_timestamp()
                WHERE actor_id = %s AND revoked_at IS NULL
                RETURNING auth_session_id, subject
                """, (actor_id,)).fetchall()
            for other in others:
                if other["auth_session_id"] is not None:
                    db.execute("""
                        INSERT INTO evidence.review_revoked_sessions (auth_session_id, subject, reason)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (auth_session_id) DO NOTHING
                        """, (other["auth_session_id"], other["subject"], "logout_global"))
    try:
        key = crypto.session_key()
        token = crypto.decrypt_secret(key, bytes(row["token_ciphertext"]), _session_aad(session_hash)).decode("utf-8")
    except (HTTPException, ValueError, UnicodeDecodeError):
        token = None
    return token, actor_id


def _supabase_logout_best_effort(token: str | None, scope: str = "local") -> None:
    if not token or scope not in ("local", "global"):
        return
    try:
        auth.supabase_auth_request("POST", f"/auth/v1/logout?scope={scope}", token=token, timeout=3)
    except HTTPException:
        pass


def _set_login_cookie(response: Response, state_token: str) -> None:
    response.set_cookie(_LOGIN, state_token, max_age=_LOGIN_TTL, secure=True, httponly=True, samesite="lax", path="/")


def _clear_login_cookie(response: Response) -> None:
    response.delete_cookie(_LOGIN, secure=True, httponly=True, samesite="lax", path="/")


def _set_session_cookie(response: Response, cookie_token: str, max_age: int) -> None:
    response.set_cookie(_SESSION, cookie_token, max_age=max_age, secure=True, httponly=True, samesite="strict", path="/")


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(_SESSION, secure=True, httponly=True, samesite="strict", path="/")


def _html_page(title: str, body: str, *, status_code: int = 200) -> HTMLResponse:
    safe_title = html.escape(title, quote=True)
    doc = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{safe_title} · The Human Record</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;background:#f4f5f7;color:#111827;"
        "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:16px}"
        "main{background:#fff;border:1px solid #d1d5db;border-radius:8px;max-width:420px;width:100%;padding:28px}"
        "h1{font-size:1.25rem;margin:0 0 8px}p{font-size:.9rem;line-height:1.45;color:#374151}"
        "label{display:block;font-size:.85rem;font-weight:600;margin:14px 0 4px}"
        "input{width:100%;box-sizing:border-box;padding:9px 10px;border:1px solid #9ca3af;border-radius:6px;font-size:.95rem}"
        "button{margin-top:18px;width:100%;padding:10px;background:#1f3f5c;color:#fff;border:0;border-radius:6px;"
        "font-size:.95rem;font-weight:600;cursor:pointer}"
        ".err{background:#fef2f2;border:1px solid #fca5a5;color:#991b1b;padding:10px;border-radius:6px;font-size:.88rem;margin:12px 0}"
        ".qr{display:block;margin:12px auto;width:200px;height:200px;border:1px solid #e5e7eb;padding:6px;background:#fff}"
        "code{display:block;word-break:break-all;background:#f3f4f6;padding:8px;border-radius:4px;font-size:.8rem;margin-top:6px}"
        ".note{font-size:.8rem;color:#4b5563;margin-top:16px}"
        "</style></head><body><main>"
        f"<h1>{safe_title}</h1>{body}</main></body></html>"
    )
    return HTMLResponse(content=doc, status_code=status_code, headers={"Content-Security-Policy": _LOGIN_CSP})


def _login_form(csrf_token: str, *, error: str | None = None, status_code: int = 200) -> HTMLResponse:
    err_html = f"<div class='err' role='alert'>{html.escape(error, quote=True)}</div>" if error else ""
    body = (
        "<p>Authorized editorial reviewers only. Public registration is disabled.</p>"
        f"{err_html}"
        "<form method='post' action='/review-auth/login' autocomplete='off'>"
        f"<input type='hidden' name='csrf_token' value='{html.escape(csrf_token, quote=True)}'>"
        "<label for='email'>Email</label>"
        "<input id='email' name='email' type='email' required maxlength='254' autocomplete='username'>"
        "<label for='password'>Password</label>"
        "<input id='password' name='password' type='password' required maxlength='256' autocomplete='current-password'>"
        "<button type='submit'>Continue to MFA</button>"
        "</form>"
        "<p class='note'>TOTP authenticator verification is required for every reviewer session.</p>"
    )
    return _html_page("Reviewer sign-in", body, status_code=status_code)


def _mfa_form(csrf_token: str, *, action: str, title: str, prompt: str,
              error: str | None = None, extra_html: str = "", status_code: int = 200) -> HTMLResponse:
    err_html = f"<div class='err' role='alert'>{html.escape(error, quote=True)}</div>" if error else ""
    body = (
        f"<p>{html.escape(prompt, quote=True)}</p>"
        f"{extra_html}{err_html}"
        f"<form method='post' action='{html.escape(action, quote=True)}' autocomplete='off'>"
        f"<input type='hidden' name='csrf_token' value='{html.escape(csrf_token, quote=True)}'>"
        "<label for='code'>6-digit authenticator code</label>"
        "<input id='code' name='code' type='text' inputmode='numeric' pattern='[0-9]{6}' "
        "maxlength='6' minlength='6' required autocomplete='one-time-code'>"
        "<button type='submit'>Verify and open workspace</button>"
        "</form>"
    )
    return _html_page(title, body, status_code=status_code)


def _safe_qr_data_uri(raw_qr: object) -> str | None:
    if not isinstance(raw_qr, str) or not raw_qr or len(raw_qr) > 524288:
        return None
    stripped = raw_qr.lstrip()
    if stripped.startswith("data:image/svg+xml;base64,"):
        return stripped
    if stripped.startswith("data:image/svg+xml;"):
        _, sep, payload = stripped.partition(",")
        if not sep or not payload:
            return None
        from urllib.parse import unquote
        svg = unquote(payload) if "%3C" in payload or "%3c" in payload else payload
        if "<svg" not in svg.lower():
            return None
        encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
        return f"data:image/svg+xml;base64,{encoded}"
    if stripped.startswith("<svg") or (stripped.startswith("<?xml") and "<svg" in stripped.lower()):
        encoded = base64.b64encode(stripped.encode("utf-8")).decode("ascii")
        return f"data:image/svg+xml;base64,{encoded}"
    return None


def _enroll_markup(data: dict) -> str:
    parts = []
    qr_uri = _safe_qr_data_uri(data.get("qr_code"))
    if qr_uri:
        parts.append(f"<img class='qr' alt='TOTP enrollment QR code' src='{html.escape(qr_uri, quote=True)}'>")
    secret = data.get("secret")
    if isinstance(secret, str) and 1 <= len(secret) <= 128:
        parts.append(f"<p class='note'>Manual setup key:</p><code>{html.escape(secret, quote=True)}</code>")
    uri = data.get("uri")
    if isinstance(uri, str) and uri.startswith("otpauth://totp/") and len(uri) <= 512:
        parts.append(f"<p class='note'>Authenticator URI:</p><code>{html.escape(uri, quote=True)}</code>")
    return "".join(parts)


async def _parse_form(request: Request) -> dict[str, str]:
    ctype = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if ctype != "application/x-www-form-urlencoded" or request.headers.get("content-encoding", "identity") != "identity":
        raise HTTPException(422, "invalid_request")
    buf = bytearray()
    try:
        async for chunk in request.stream():
            if len(buf) + len(chunk) > _MAX_FORM_BYTES:
                raise HTTPException(413, "request_too_large")
            buf.extend(chunk)
    except ClientDisconnect:
        raise HTTPException(400, "invalid_request") from None
    try:
        parsed = parse_qs(buf.decode("utf-8"), keep_blank_values=True, strict_parsing=False)
    except UnicodeDecodeError:
        raise HTTPException(422, "invalid_request") from None
    return {k: v[0] for k, v in parsed.items() if v}


def _active_principal(db, subject: str):
    return db.execute("""
        SELECT actor_id, roles, expires_at
        FROM evidence.review_principals
        WHERE subject = %s AND expires_at > clock_timestamp() AND cardinality(roles) > 0
        """, (subject,)).fetchone()


def _verified_totp_factors(user: dict) -> list[dict]:
    factors = user.get("factors")
    if not isinstance(factors, list):
        return []
    return [
        f for f in factors
        if isinstance(f, dict) and f.get("factor_type") == "totp" and f.get("status") == "verified"
        and isinstance(f.get("id"), str)
    ]


def _unverified_totp_factors(user: dict) -> list[dict]:
    factors = user.get("factors")
    if not isinstance(factors, list):
        return []
    return [
        f for f in factors
        if isinstance(f, dict) and f.get("factor_type") == "totp" and f.get("status") != "verified"
        and isinstance(f.get("id"), str)
    ]


def authorization(request: Request, authorization: str | None = Header(default=None)):
    if authorization is not None:
        return authorization
    session_cookie = request.cookies.get(_SESSION)
    if session_cookie:
        _browser_request(request)
        token = _load_session_token(session_cookie)
        if token:
            return "Bearer " + token
    return None


@router.get("/start")
def start(request: Request):
    origin = _origin()
    mode = auth.auth_mode()
    _rate_limit("start_ip", _client_ip(request), 20, 300)
    if mode == "supabase":
        auth.supabase_config()
        with _connect() as db:
            state_token, csrf_token = _create_login_state(db, "login", {"started": True})
        response = _login_form(csrf_token)
        _set_login_cookie(response, state_token)
        return response

    endpoint = _endpoint("REVIEW_AUTHORIZE_URL")
    client = os.environ.get("REVIEW_CLIENT_ID")
    if not client:
        raise HTTPException(503, "browser_authentication_unavailable")
    verifier = secrets.token_urlsafe(48)
    with _connect() as db:
        state, _ = _create_login_state(db, "oauth", {"verifier": verifier})
    challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urlencode({
        "response_type": "code",
        "client_id": client,
        "scope": "openid review:workspace",
        "redirect_uri": origin + "/review-auth/callback",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    response = RedirectResponse(endpoint + ("&" if "?" in endpoint else "?") + query, status_code=303)
    _set_login_cookie(response, state)
    return response


@router.post("/login")
async def login(request: Request):
    if auth.auth_mode() != "supabase":
        raise HTTPException(404, "not_found")
    _require_same_origin(request)
    auth.supabase_config()
    ip = _client_ip(request)
    _rate_limit("login_ip", ip, 10, 300)
    form = await _parse_form(request)
    email = form.get("email", "").strip().lower()
    password = form.get("password", "")
    csrf_token = form.get("csrf_token", "")
    cookie = request.cookies.get(_LOGIN, "")

    with _connect() as db:
        state = _read_login_state(db, cookie, "login", consume=True, csrf_token=csrf_token, require_csrf=True)
    if state is None:
        raise HTTPException(401, "login_invalid")
    if not email or len(email) > 254 or "@" not in email or not password or len(password) > 256:
        with _connect() as db:
            new_state, new_csrf = _create_login_state(db, "login", {"started": True})
        response = _login_form(new_csrf, error="Sign-in failed. Check your credentials and try again.", status_code=401)
        _set_login_cookie(response, new_state)
        return response

    _rate_limit("login_email", email, 5, 300)
    status, data = auth.supabase_auth_request(
        "POST", "/auth/v1/token?grant_type=password",
        body={"email": email, "password": password},
        timeout=5,
    )
    access_token = data.get("access_token") if status == 200 else None
    if not isinstance(access_token, str) or not 1 <= len(access_token) <= 8000:
        _audit_event("login_failed", "invalid_credentials")
        with _connect() as db:
            new_state, new_csrf = _create_login_state(db, "login", {"started": True})
        response = _login_form(new_csrf, error="Sign-in failed. Check your credentials and try again.", status_code=401)
        _set_login_cookie(response, new_state)
        return response

    try:
        identity = auth.decode_aal1_for_mfa(access_token)
    except HTTPException as exc:
        _supabase_logout_best_effort(access_token)
        _audit_event("login_failed", str(exc.detail))
        raise

    with _connect() as db:
        revoked = db.execute(
            "SELECT 1 FROM evidence.review_revoked_sessions WHERE auth_session_id = %s",
            (identity.auth_session_id,),
        ).fetchone()
        principal = _active_principal(db, identity.subject)
    if revoked or not principal:
        _supabase_logout_best_effort(access_token)
        _audit_event("login_unprovisioned", "access_denied", actor_id=principal["actor_id"] if principal else None)
        response = _html_page(
            "Access denied",
            "<div class='err' role='alert'>This account is not authorized for the reviewer workspace.</div>",
            status_code=403,
        )
        _clear_login_cookie(response)
        return response

    user = auth.fetch_supabase_user(access_token)
    if user.get("id") != identity.subject or user.get("deleted_at") is not None:
        _supabase_logout_best_effort(access_token)
        raise HTTPException(401, "session_invalid")

    verified = _verified_totp_factors(user)
    if verified:
        factor_id = verified[0]["id"]
        with _connect() as db:
            new_state, _ = _create_login_state(db, "mfa", {
                "subject": identity.subject,
                "auth_session_id": str(identity.auth_session_id),
                "factor_id": factor_id,
                "aal1_token": access_token,
            })
        response = RedirectResponse("/review-auth/mfa", status_code=303)
        _set_login_cookie(response, new_state)
        return response

    for stale in _unverified_totp_factors(user):
        try:
            auth.supabase_auth_request("DELETE", f"/auth/v1/factors/{stale['id']}", token=access_token, timeout=3)
        except HTTPException:
            pass
    enroll_status, enroll_data = auth.supabase_auth_request(
        "POST", "/auth/v1/factors",
        body={"factor_type": "totp", "friendly_name": "The Human Record"},
        token=access_token,
        timeout=10,
        max_bytes=524288,
    )
    factor_id = enroll_data.get("id") if enroll_status in (200, 201) else None
    totp_info = enroll_data.get("totp") if isinstance(enroll_data.get("totp"), dict) else {}
    if not isinstance(factor_id, str) or not factor_id:
        _supabase_logout_best_effort(access_token)
        raise HTTPException(503, "authentication_unavailable")
    with _connect() as db:
        new_state, _ = _create_login_state(db, "enroll", {
            "subject": identity.subject,
            "auth_session_id": str(identity.auth_session_id),
            "factor_id": factor_id,
            "aal1_token": access_token,
            "qr_code": totp_info.get("qr_code"),
            "secret": totp_info.get("secret"),
            "uri": totp_info.get("uri"),
        })
    response = RedirectResponse("/review-auth/enroll", status_code=303)
    _set_login_cookie(response, new_state)
    return response


@router.get("/mfa")
def mfa_page(request: Request):
    if auth.auth_mode() != "supabase":
        raise HTTPException(404, "not_found")
    _origin()
    cookie = request.cookies.get(_LOGIN, "")
    with _connect() as db:
        state = _read_login_state(db, cookie, "mfa")
        if state is None:
            raise HTTPException(401, "login_invalid")
        # Issue a fresh CSRF token tied to the existing login row? Reuse deterministic HMAC derived from state token.
        csrf_token = hmac.new(crypto.session_key(), ("csrf:" + cookie).encode("utf-8"), sha256).hexdigest()
        db.execute("UPDATE evidence.review_login_state SET csrf_hash = %s WHERE state_hash = %s",
                   (crypto.sha256_bytes(csrf_token), crypto.sha256_bytes(cookie)))
    return _mfa_form(
        csrf_token,
        action="/review-auth/mfa",
        title="Verify authenticator",
        prompt="Enter the 6-digit code from your authenticator app to complete sign-in.",
    )


@router.get("/enroll")
def enroll_page(request: Request):
    if auth.auth_mode() != "supabase":
        raise HTTPException(404, "not_found")
    _origin()
    cookie = request.cookies.get(_LOGIN, "")
    with _connect() as db:
        state = _read_login_state(db, cookie, "enroll")
        if state is None:
            raise HTTPException(401, "login_invalid")
        payload, _, _ = state
        csrf_token = hmac.new(crypto.session_key(), ("csrf:" + cookie).encode("utf-8"), sha256).hexdigest()
        db.execute("UPDATE evidence.review_login_state SET csrf_hash = %s WHERE state_hash = %s",
                   (crypto.sha256_bytes(csrf_token), crypto.sha256_bytes(cookie)))
    return _mfa_form(
        csrf_token,
        action="/review-auth/enroll",
        title="Enroll TOTP MFA",
        prompt="Scan this QR code or enter the setup key in your authenticator app, then verify a 6-digit code.",
        extra_html=_enroll_markup(payload),
    )


def _complete_totp(request: Request, form: dict[str, str], *, kind: str):
    origin = _require_same_origin(request)
    ip = _client_ip(request)
    _rate_limit("mfa_ip", ip, 15, 300)
    cookie = request.cookies.get(_LOGIN, "")
    csrf_token = form.get("csrf_token", "")
    code = form.get("code", "").strip()

    with _connect() as db:
        state = _read_login_state(
            db, cookie, kind,
            csrf_token=csrf_token, require_csrf=True, increment_attempt=True,
        )
        if state is None:
            existing = _read_login_state(db, cookie, kind)
            if existing is not None and existing[2] >= _MAX_MFA_ATTEMPTS:
                _delete_login_state(db, cookie)
                _supabase_logout_best_effort(existing[0].get("aal1_token"))
                _audit_event("mfa_locked", "too_many_attempts")
            raise HTTPException(401, "login_invalid")
        payload, _, attempts = state

    subject = payload.get("subject", "")
    factor_id = payload.get("factor_id", "")
    aal1_token = payload.get("aal1_token", "")
    _rate_limit("mfa_subject", subject, 10, 300)

    def _retry_error(message: str):
        if attempts >= _MAX_MFA_ATTEMPTS:
            with _connect() as db:
                _delete_login_state(db, cookie)
            _supabase_logout_best_effort(aal1_token)
            _audit_event("mfa_locked", "too_many_attempts")
            response = _html_page(
                "Verification locked",
                "<div class='err' role='alert'>Too many failed attempts. Start sign-in again.</div>",
                status_code=401,
            )
            _clear_login_cookie(response)
            return response
        extra = _enroll_markup(payload) if kind == "enroll" else ""
        return _mfa_form(
            csrf_token,
            action=f"/review-auth/{kind}",
            title="Enroll TOTP MFA" if kind == "enroll" else "Verify authenticator",
            prompt=(
                "Scan this QR code or enter the setup key in your authenticator app, then verify a 6-digit code."
                if kind == "enroll"
                else "Enter the 6-digit code from your authenticator app to complete sign-in."
            ),
            error=message,
            extra_html=extra,
            status_code=401,
        )

    if not _TOTP_CODE.fullmatch(code) or not factor_id or not aal1_token:
        _audit_event("mfa_failed", "invalid_code_format")
        return _retry_error("Enter a valid 6-digit authenticator code.")

    if kind == "enroll":
        current_user = auth.fetch_supabase_user(aal1_token)
        if _verified_totp_factors(current_user):
            with _connect() as db:
                _delete_login_state(db, cookie)
            _supabase_logout_best_effort(aal1_token)
            raise HTTPException(409, "mfa_already_enrolled")

    try:
        factor_uuid = str(UUID(factor_id))
    except ValueError:
        raise HTTPException(401, "login_invalid") from None

    ch_status, ch_data = auth.supabase_auth_request(
        "POST", f"/auth/v1/factors/{factor_uuid}/challenge",
        body={}, token=aal1_token, timeout=5,
    )
    challenge_id = ch_data.get("id") if ch_status == 200 else None
    if not isinstance(challenge_id, str) or not challenge_id:
        raise HTTPException(503, "authentication_unavailable")

    v_status, v_data = auth.supabase_auth_request(
        "POST", f"/auth/v1/factors/{factor_uuid}/verify",
        body={"challenge_id": challenge_id, "code": code},
        token=aal1_token, timeout=5,
    )
    aal2_token = v_data.get("access_token") if v_status == 200 else None
    if not isinstance(aal2_token, str) or not 1 <= len(aal2_token) <= 8000:
        _audit_event("mfa_failed", "verification_rejected")
        return _retry_error("Invalid verification code. Try again.")

    identity = auth.verify_supabase_token(aal2_token)
    if identity.subject != subject or str(identity.auth_session_id) != payload.get("auth_session_id"):
        _supabase_logout_best_effort(aal2_token)
        raise HTTPException(401, "session_invalid")

    old_session = request.cookies.get(_SESSION)
    if old_session:
        _revoke_session_cookie(old_session)
    with _connect(serializable=True) as db:
        if db.execute(
            "SELECT 1 FROM evidence.review_revoked_sessions WHERE auth_session_id = %s",
            (identity.auth_session_id,),
        ).fetchone():
            raise HTTPException(401, "session_invalid")
        try:
            live = db.execute(
                "SELECT evidence.supabase_session_active(%s::uuid, %s::uuid) AS active",
                (identity.subject, identity.auth_session_id),
            ).fetchone()
        except psycopg.errors.UndefinedFunction:
            raise HTTPException(503, "authentication_unavailable") from None
        if not live or live["active"] is not True:
            raise HTTPException(401, "session_invalid")
        principal = _active_principal(db, identity.subject)
        if not principal:
            raise HTTPException(403, "role_required")
        _delete_login_state(db, cookie)
        session_cookie, max_age = _create_session(db, identity, aal2_token, principal["actor_id"])
        if kind == "enroll":
            store.audit(db, principal["actor_id"], "reviewer", "totp_enrolled", "mfa_enrollment")
        store.audit(db, principal["actor_id"], "reviewer", "browser_sign_in", "mfa_verified")

    response = RedirectResponse(origin + "/review", status_code=303)
    _clear_login_cookie(response)
    _set_session_cookie(response, session_cookie, max_age)
    return response


@router.post("/mfa")
async def mfa_verify(request: Request):
    if auth.auth_mode() != "supabase":
        raise HTTPException(404, "not_found")
    form = await _parse_form(request)
    return _complete_totp(request, form, kind="mfa")


@router.post("/enroll")
async def enroll_verify(request: Request):
    if auth.auth_mode() != "supabase":
        raise HTTPException(404, "not_found")
    form = await _parse_form(request)
    return _complete_totp(request, form, kind="enroll")


def _exchange(code: str, verifier: str, origin: str) -> str:
    endpoint = _endpoint("REVIEW_TOKEN_URL")
    token_auth = os.environ.get("REVIEW_TOKEN_AUTHORIZATION")
    if not token_auth:
        raise HTTPException(503, "browser_authentication_unavailable")
    request = URLRequest(
        endpoint,
        data=urlencode({
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": origin + "/review-auth/callback",
            "code_verifier": verifier,
        }).encode(),
        headers={
            "Authorization": token_auth,
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
    )
    try:
        with build_opener(NoRedirect()).open(request, timeout=5) as response:
            raw = response.read(32769)
            if len(raw) > 32768:
                raise ValueError("oversize_token_response")
            data = json.loads(raw)
        token = data["access_token"]
        if not isinstance(token, str) or not 1 <= len(token) <= 8000 or data.get("token_type", "").lower() != "bearer":
            raise ValueError("invalid_token_response")
        return token
    except (URLError, OSError, ValueError, KeyError, TypeError, AttributeError, HTTPClientError):
        raise HTTPException(503, "browser_authentication_unavailable") from None


NoRedirect = auth.NoRedirect


@router.get("/callback")
def callback(request: Request, code: str = "", state: str = ""):
    if auth.auth_mode() != "introspection":
        raise HTTPException(404, "not_found")
    from .api import execute

    origin = _origin()
    cookie = request.cookies.get(_LOGIN, "")
    if (not code or len(code) > 4096 or not state or not state.isascii()
            or not cookie.isascii() or len(state) > 64 or not secrets.compare_digest(state, cookie)):
        raise HTTPException(401, "login_invalid")
    with _connect() as db:
        loaded = _read_login_state(db, state, "oauth", consume=True)
    if not loaded:
        raise HTTPException(401, "login_invalid")
    verifier = loaded[0].get("verifier")
    if not isinstance(verifier, str) or not verifier:
        raise HTTPException(401, "login_invalid")
    token = _exchange(code, verifier, origin)
    actor = execute("Bearer " + token, "reviewer", "browser_sign_in", work=lambda db, a: {"actor_id": a["actor_id"]})
    identity = auth.verify_token(token)
    old_session = request.cookies.get(_SESSION)
    if old_session:
        _revoke_session_cookie(old_session)
    with _connect() as db:
        session_cookie, max_age = _create_session(db, identity, token, actor["actor_id"])
    response = RedirectResponse(origin + "/#/review", status_code=303)
    _clear_login_cookie(response)
    _set_session_cookie(response, session_cookie, max_age)
    return response


@router.post("/logout")
def logout(request: Request, scope: str = "local"):
    _browser_request(request)
    if scope not in ("local", "global"):
        raise HTTPException(422, "invalid_request")
    cookie = request.cookies.get(_SESSION)
    if cookie:
        token, actor_id = _revoke_session_cookie(cookie, scope=scope)
        if auth.auth_mode() == "supabase":
            _supabase_logout_best_effort(token, scope=scope)
        if actor_id is not None:
            _audit_event("browser_logout", f"scope_{scope}", actor_id=actor_id)
    response = Response(status_code=204)
    _clear_session_cookie(response)
    return response
