"""Fail-closed token verification for Supabase Auth (JWKS + live check) and RFC 7662 introspection."""

import json
import logging
import os
import threading
import time
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPException as HTTPClientError
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

import jwt
from fastapi import HTTPException

_log = logging.getLogger("uvicorn.error")

_ALLOWED_ALGS = ("ES256", "RS256", "EdDSA")
_MAX_ACCESS_TTL = 900
_CLOCK_SKEW = 30
_JWKS_TTL = 300
_JWKS_REFRESH_COOLDOWN = 30
_MAX_RESPONSE_BYTES = 65536

_jwks_lock = threading.Lock()
_jwks_cache: dict[str, tuple[float, dict[str, dict]]] = {}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class AuthIdentity:
    subject: str
    auth_session_id: UUID | None
    expires_at: float
    mode: str


def auth_mode() -> str:
    explicit = os.environ.get("REVIEW_AUTH_MODE", "").strip().lower()
    if explicit:
        if explicit not in ("supabase", "introspection"):
            raise HTTPException(503, "authentication_unavailable")
        return explicit
    has_supabase = bool(os.environ.get("SUPABASE_URL", "").strip())
    has_introspection = bool(os.environ.get("REVIEW_INTROSPECTION_URL", "").strip())
    if has_supabase and not has_introspection:
        return "supabase"
    if has_introspection and not has_supabase:
        return "introspection"
    raise HTTPException(503, "authentication_unavailable")


def _https_origin(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.netloc or parsed.username
            or parsed.password or parsed.path or parsed.query or parsed.fragment):
        raise HTTPException(503, "authentication_unavailable")
    return value


def supabase_config() -> tuple[str, str, str, str]:
    base_url = _https_origin(os.environ.get("SUPABASE_URL", "").strip())
    api_key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "").strip()
    if not api_key or not api_key.isascii() or any(c in api_key for c in "\r\n"):
        raise HTTPException(503, "authentication_unavailable")
    issuer = os.environ.get("REVIEW_JWT_ISSUER", "").strip() or f"{base_url}/auth/v1"
    parsed_iss = urlsplit(issuer)
    if parsed_iss.scheme != "https" or not parsed_iss.netloc or parsed_iss.username or parsed_iss.query or parsed_iss.fragment:
        raise HTTPException(503, "authentication_unavailable")
    audience = os.environ.get("REVIEW_JWT_AUDIENCE", "").strip() or "authenticated"
    return base_url, api_key, issuer.rstrip("/"), audience


def _decode_body(raw: bytes, encoding: str, max_bytes: int) -> bytes:
    enc = encoding.strip().lower()
    if enc in ("", "identity"):
        return raw
    if enc == "gzip":
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out = dec.decompress(raw, max_bytes + 1)
        if len(out) > max_bytes or not dec.eof:
            raise ValueError("response_too_large")
        return out
    raise ValueError(f"unsupported_encoding:{enc}")


def _read_json(request: Request, *, timeout: int = 5, max_bytes: int = _MAX_RESPONSE_BYTES) -> tuple[int, dict]:
    safe_path = urlsplit(request.full_url).path
    status = None
    enc = ""
    raw_len = None
    try:
        with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            status = response.status
            enc = response.headers.get("Content-Encoding", "")
            raw = response.read(max_bytes + 1)
            raw_len = len(raw)
            if raw_len > max_bytes:
                raise ValueError("response_too_large")
            if not raw:
                return status, {}
            decoded = _decode_body(raw, enc, max_bytes)
            data = json.loads(decoded)
            if not isinstance(data, dict):
                raise ValueError("invalid_json_root")
            return status, data
    except HTTPError as exc:
        try:
            raw = exc.read(max_bytes + 1)
            if not raw or len(raw) > max_bytes:
                return exc.code, {}
            decoded = _decode_body(raw, exc.headers.get("Content-Encoding", ""), max_bytes)
            data = json.loads(decoded)
            return exc.code, data if isinstance(data, dict) else {}
        except (ValueError, OSError, zlib.error):
            return exc.code, {}
    except (URLError, OSError, ValueError, HTTPClientError, zlib.error) as exc:
        _log.warning(
            "auth_upstream_error method=%s path=%s status=%s enc=%s bytes=%s exc=%s",
            request.get_method(), safe_path, status, enc or "identity", raw_len, type(exc).__name__,
        )
        raise HTTPException(503, "authentication_unavailable") from None


def supabase_auth_request(method: str, path: str, *, body: dict | None = None,
                          token: str | None = None, timeout: int = 5,
                          max_bytes: int = _MAX_RESPONSE_BYTES) -> tuple[int, dict]:
    if not path.startswith("/auth/v1/") or ".." in path or "\\" in path:
        raise HTTPException(503, "authentication_unavailable")
    base_url, api_key, _, _ = supabase_config()
    headers = {"apikey": api_key, "Accept": "application/json", "Accept-Encoding": "identity"}
    data = None
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    request = Request(base_url + path, data=data, headers=headers, method=method)
    return _read_json(request, timeout=timeout, max_bytes=max_bytes)


def _fetch_jwks(issuer: str, *, force_refresh: bool = False, missing_kid: str | None = None) -> dict[str, dict]:
    jwks_url = f"{issuer}/.well-known/jwks.json"
    now = time.monotonic()
    with _jwks_lock:
        cached = _jwks_cache.get(jwks_url)
        if cached is not None:
            fetched_at, keys = cached
            age = now - fetched_at
            if not force_refresh and age < _JWKS_TTL:
                return keys
            if force_refresh and missing_kid is not None and missing_kid in keys and age < _JWKS_TTL:
                return keys
            if force_refresh and age < _JWKS_REFRESH_COOLDOWN:
                return keys

    request = Request(jwks_url, headers={"Accept": "application/json"}, method="GET")
    status, data = _read_json(request, timeout=5, max_bytes=32768)
    if status != 200 or not isinstance(data.get("keys"), list):
        raise HTTPException(503, "authentication_unavailable")
    parsed: dict[str, dict] = {}
    for entry in data["keys"]:
        if isinstance(entry, dict) and isinstance(entry.get("kid"), str) and 1 <= len(entry["kid"]) <= 255:
            parsed[entry["kid"]] = entry
    if not parsed:
        raise HTTPException(503, "authentication_unavailable")
    with _jwks_lock:
        _jwks_cache[jwks_url] = (time.monotonic(), parsed)
    return parsed


def clear_jwks_cache() -> None:
    with _jwks_lock:
        _jwks_cache.clear()


def _parse_uuid(value: object) -> UUID:
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise HTTPException(401, "session_invalid")
    try:
        return UUID(value)
    except ValueError:
        raise HTTPException(401, "session_invalid") from None


def _parse_iso_ts(value: object) -> float | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise HTTPException(401, "session_invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(401, "session_invalid") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _verify_supabase_jwt(token: str, *, require_mfa: bool) -> AuthIdentity:
    _, _, issuer, audience = supabase_config()
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        raise HTTPException(401, "session_invalid") from None
    alg = header.get("alg")
    kid = header.get("kid")
    if alg not in _ALLOWED_ALGS or not isinstance(kid, str) or not 1 <= len(kid) <= 255:
        raise HTTPException(401, "session_invalid")

    keys = _fetch_jwks(issuer)
    jwk_data = keys.get(kid)
    if jwk_data is None:
        keys = _fetch_jwks(issuer, force_refresh=True, missing_kid=kid)
        jwk_data = keys.get(kid)
    if jwk_data is None:
        raise HTTPException(401, "session_invalid")
    jwk_alg = jwk_data.get("alg")
    jwk_kty = jwk_data.get("kty")
    jwk_use = jwk_data.get("use")
    jwk_ops = jwk_data.get("key_ops")
    if (jwk_alg is not None and jwk_alg != alg) or jwk_kty not in ("EC", "RSA", "OKP"):
        raise HTTPException(401, "session_invalid")
    if jwk_use is not None and jwk_use != "sig":
        raise HTTPException(401, "session_invalid")
    if jwk_ops is not None and (not isinstance(jwk_ops, list) or "verify" not in jwk_ops):
        raise HTTPException(401, "session_invalid")
    try:
        signing_key = jwt.PyJWK.from_dict(jwk_data, algorithm=alg).key
        claims = jwt.decode(
            token,
            signing_key,
            algorithms=[alg],
            issuer=issuer,
            audience=audience,
            leeway=0,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError:
        raise HTTPException(401, "session_invalid") from None

    now = time.time()
    exp = claims.get("exp")
    if type(exp) not in (int, float) or not now < exp <= now + _MAX_ACCESS_TTL:
        raise HTTPException(401, "session_invalid")
    iat = claims.get("iat")
    if iat is not None and (type(iat) not in (int, float) or iat > now + _CLOCK_SKEW):
        raise HTTPException(401, "session_invalid")
    nbf = claims.get("nbf")
    if nbf is not None and (type(nbf) not in (int, float) or nbf > now + _CLOCK_SKEW):
        raise HTTPException(401, "session_invalid")

    subject_id = _parse_uuid(claims.get("sub"))
    session_id = _parse_uuid(claims.get("session_id"))

    if require_mfa:
        if claims.get("aal") != "aal2":
            raise HTTPException(403, "privileged_session_required")
        amr = claims.get("amr")
        has_totp = (
            isinstance(amr, list)
            and any(
                isinstance(entry, dict)
                and entry.get("method") == "totp"
                and type(entry.get("timestamp")) in (int, float)
                and entry["timestamp"] <= now + _CLOCK_SKEW
                for entry in amr
            )
        )
        if not has_totp:
            raise HTTPException(403, "privileged_session_required")

    return AuthIdentity(
        subject=str(subject_id),
        auth_session_id=session_id,
        expires_at=float(exp),
        mode="supabase",
    )


def fetch_supabase_user(token: str) -> dict:
    status, data = supabase_auth_request("GET", "/auth/v1/user", token=token, timeout=5)
    if status in (401, 403):
        raise HTTPException(401, "session_invalid")
    if status != 200 or not isinstance(data.get("id"), str):
        raise HTTPException(503, "authentication_unavailable")
    return data


def verify_supabase_token(token: str, *, check_user: bool = True) -> AuthIdentity:
    identity = _verify_supabase_jwt(token, require_mfa=True)
    if check_user:
        user = fetch_supabase_user(token)
        if str(_parse_uuid(user.get("id"))) != identity.subject:
            raise HTTPException(401, "session_invalid")
        if user.get("deleted_at") is not None:
            raise HTTPException(401, "session_invalid")
        banned_until = _parse_iso_ts(user.get("banned_until"))
        if banned_until is not None and banned_until > time.time():
            raise HTTPException(401, "session_invalid")
    return identity


def decode_aal1_for_mfa(token: str) -> AuthIdentity:
    """Validate an initial password-verified JWT strictly for the server-side MFA challenge/enrollment flow."""
    return _verify_supabase_jwt(token, require_mfa=False)


def _introspect_identity(token: str) -> AuthIdentity:
    endpoint = os.environ.get("REVIEW_INTROSPECTION_URL", "")
    issuer = os.environ.get("REVIEW_ISSUER")
    audience = os.environ.get("REVIEW_AUDIENCE")
    credentials = os.environ.get("REVIEW_INTROSPECTION_AUTHORIZATION")
    client = os.environ.get("REVIEW_CLIENT_ID")
    if urlsplit(endpoint).scheme != "https" or not all((issuer, audience, credentials, client)):
        raise HTTPException(503, "authentication_unavailable")
    request = Request(
        endpoint,
        data=urlencode({"token": token, "token_type_hint": "access_token"}).encode(),
        headers={
            "Authorization": credentials,
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
    )
    status, data = _read_json(request, timeout=5, max_bytes=32768)
    if status != 200:
        raise HTTPException(503, "authentication_unavailable")
    aud = data.get("aud")
    subject = data.get("sub")
    exp = data.get("exp")
    if (data.get("active") is not True or data.get("iss") != issuer
            or not (aud == audience or isinstance(aud, list) and audience in aud)
            or data.get("client_id") != client
            or type(exp) not in (float, int) or not time.time() < exp <= time.time() + _MAX_ACCESS_TTL
            or not isinstance(subject, str) or not 1 <= len(subject) <= 255):
        raise HTTPException(401, "session_invalid")
    scope = data.get("scope")
    amr = data.get("amr")
    if not isinstance(scope, str) or "review:workspace" not in scope.split() or not isinstance(amr, list) or "mfa" not in amr:
        raise HTTPException(403, "privileged_session_required")
    return AuthIdentity(subject=subject, auth_session_id=None, expires_at=float(exp), mode="introspection")


def verify_token(token: str) -> AuthIdentity:
    if auth_mode() == "supabase":
        return verify_supabase_token(token)
    return _introspect_identity(token)


def introspect(token: str) -> str:
    """Backwards-compatible helper returning the verified immutable subject."""
    return verify_token(token).subject
