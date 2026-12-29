"""Regression tests for native Supabase Auth, MFA, revocation, encryption, rate limits, and DB isolation."""

import asyncio
import base64
import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import UUID, uuid4

import jwt
import psycopg
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from psycopg.rows import dict_row

from backend.main import app
from backend.migrate import migrate
from backend.review import auth, crypto, session


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _ec_keypair(kid: str):
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": kid, "alg": "ES256", "use": "sig", "key_ops": ["verify"]})
    return private_key, jwk


def _mint(private_key, kid: str, *, sub: str, sid: str, issuer: str, audience: str = "authenticated",
          alg: str = "ES256", exp_offset: int = 600, iat_offset: int = -5, aal: str = "aal2",
          amr: list | None = None, extra: dict | None = None) -> str:
    now = int(time.time())
    payload = {
        "iss": issuer,
        "aud": audience,
        "sub": sub,
        "session_id": sid,
        "exp": now + exp_offset,
        "iat": now + iat_offset,
        "aal": aal,
        "amr": [{"method": "password", "timestamp": now - 10}, {"method": "totp", "timestamp": now - 5}]
        if amr is None else amr,
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, private_key, algorithm=alg, headers={"kid": kid})


async def _asgi(method: str, path: str, *, body: bytes = b"", headers: list[tuple[bytes, bytes]] | None = None):
    messages = []
    from urllib.parse import urlsplit
    uri = urlsplit(path)
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        messages.append(message)

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "method": method,
            "path": uri.path,
            "raw_path": uri.path.encode(),
            "query_string": uri.query.encode(),
            "headers": headers or [],
            "scheme": "https",
            "server": ("record.example", 443),
            "client": ("198.51.100.10", 12345),
            "root_path": "",
            "http_version": "1.1",
        },
        receive,
        send,
    )
    start = messages[0]
    data = b"".join(m.get("body", b"") for m in messages[1:])
    return start["status"], dict(start["headers"]), data


class _StubResponse:
    def __init__(self, status: int, payload: dict):
        self.status = status
        self._raw = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size: int = -1):
        return self._raw


class SupabaseCryptoAndAuthUnitTests(unittest.TestCase):
    def setUp(self):
        auth.clear_jwks_cache()
        self.issuer = "https://proj.supabase.co/auth/v1"
        self.kid = "kid-es256-1"
        self.priv, self.jwk = _ec_keypair(self.kid)
        self.sub = str(uuid4())
        self.sid = str(uuid4())
        self.session_key = _b64url(os.urandom(32))
        self.env = patch.dict(os.environ, {
            "REVIEW_AUTH_MODE": "supabase",
            "SUPABASE_URL": "https://proj.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_testkey",
            "REVIEW_JWT_AUDIENCE": "authenticated",
            "REVIEW_SESSION_KEY": self.session_key,
            "REVIEW_WEB_ORIGIN": "https://record.example",
            "TRACKER_ENV": "demo",
            "TRACKER_MIN_SAFE_BUILD": "2",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def _mock_http(self, *, user_status=200, user_payload=None, keys=None):
        jwks = {"keys": [self.jwk] if keys is None else keys}
        user = {"id": self.sub, "deleted_at": None, "banned_until": None} if user_payload is None else user_payload

        def fake_open(req, timeout):
            if req.full_url.endswith("/.well-known/jwks.json"):
                return _StubResponse(200, jwks)
            if req.full_url.endswith("/auth/v1/user"):
                return _StubResponse(user_status, user)
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        return patch.object(auth, "build_opener") if False else patch.object(
            auth, "_read_json", side_effect=lambda req, timeout=5, max_bytes=65536: (
                (200, jwks) if req.full_url.endswith("/.well-known/jwks.json")
                else (user_status, user) if req.full_url.endswith("/auth/v1/user")
                else (500, {})
            )
        )

    def test_valid_es256_aal2_totp_token_passes(self):
        token = _mint(self.priv, self.kid, sub=self.sub, sid=self.sid, issuer=self.issuer)
        with self._mock_http():
            ident = auth.verify_supabase_token(token)
        self.assertEqual(ident.subject, self.sub)
        self.assertEqual(ident.auth_session_id, UUID(self.sid))
        self.assertEqual(ident.mode, "supabase")

    def test_rejects_aal1_and_missing_totp_amr(self):
        aal1 = _mint(self.priv, self.kid, sub=self.sub, sid=self.sid, issuer=self.issuer, aal="aal1")
        pwd_only = _mint(
            self.priv, self.kid, sub=self.sub, sid=self.sid, issuer=self.issuer,
            amr=[{"method": "password", "timestamp": int(time.time()) - 5}],
        )
        legacy_str = _mint(
            self.priv, self.kid, sub=self.sub, sid=self.sid, issuer=self.issuer,
            amr=["mfa"],
        )
        with self._mock_http():
            for bad in (aal1, pwd_only, legacy_str):
                with self.assertRaises(HTTPException) as ctx:
                    auth.verify_supabase_token(bad)
                self.assertEqual(ctx.exception.status_code, 403)

    def test_rejects_expired_and_overlong_tokens(self):
        expired = _mint(self.priv, self.kid, sub=self.sub, sid=self.sid, issuer=self.issuer, exp_offset=-10)
        too_long = _mint(self.priv, self.kid, sub=self.sub, sid=self.sid, issuer=self.issuer, exp_offset=3600)
        with self._mock_http():
            for bad in (expired, too_long):
                with self.assertRaises(HTTPException) as ctx:
                    auth.verify_supabase_token(bad)
                self.assertEqual(ctx.exception.status_code, 401)

    def test_rejects_wrong_issuer_audience_missing_session_and_hs256(self):
        wrong_iss = _mint(self.priv, self.kid, sub=self.sub, sid=self.sid, issuer="https://evil.example/auth/v1")
        wrong_aud = _mint(self.priv, self.kid, sub=self.sub, sid=self.sid, issuer=self.issuer, audience="anon")
        hs256 = jwt.encode(
            {
                "iss": self.issuer, "aud": "authenticated", "sub": self.sub, "session_id": self.sid,
                "exp": int(time.time()) + 300, "aal": "aal2",
                "amr": [{"method": "totp", "timestamp": int(time.time()) - 5}],
            },
            "secret-at-least-32-bytes-long-000000", algorithm="HS256", headers={"kid": self.kid},
        )
        no_sid_payload = {
            "iss": self.issuer, "aud": "authenticated", "sub": self.sub,
            "exp": int(time.time()) + 300, "aal": "aal2",
            "amr": [{"method": "totp", "timestamp": int(time.time()) - 5}],
        }
        no_sid = jwt.encode(no_sid_payload, self.priv, algorithm="ES256", headers={"kid": self.kid})
        with self._mock_http():
            for bad in (wrong_iss, wrong_aud, hs256, no_sid):
                with self.assertRaises(HTTPException) as ctx:
                    auth.verify_supabase_token(bad)
                self.assertEqual(ctx.exception.status_code, 401)

    def test_rejects_oct_or_wrong_key_use_jwk(self):
        bad_jwk = dict(self.jwk, kty="oct")
        token = _mint(self.priv, self.kid, sub=self.sub, sid=self.sid, issuer=self.issuer)
        with self._mock_http(keys=[bad_jwk]):
            with self.assertRaises(HTTPException) as ctx:
                auth.verify_supabase_token(token)
            self.assertEqual(ctx.exception.status_code, 401)

    def test_rejects_revoked_banned_deleted_and_fails_closed_on_outage(self):
        token = _mint(self.priv, self.kid, sub=self.sub, sid=self.sid, issuer=self.issuer)
        with self._mock_http(user_status=403, user_payload={"error_code": "session_not_found"}):
            with self.assertRaises(HTTPException) as ctx:
                auth.verify_supabase_token(token)
            self.assertEqual(ctx.exception.status_code, 401)
        with self._mock_http(user_payload={"id": self.sub, "banned_until": "2099-01-01T00:00:00Z"}):
            with self.assertRaises(HTTPException) as ctx:
                auth.verify_supabase_token(token)
            self.assertEqual(ctx.exception.status_code, 401)
        with self._mock_http(user_payload={"id": self.sub, "deleted_at": "2026-01-01T00:00:00Z"}):
            with self.assertRaises(HTTPException) as ctx:
                auth.verify_supabase_token(token)
            self.assertEqual(ctx.exception.status_code, 401)
        with self._mock_http(user_status=503, user_payload={}):
            with self.assertRaises(HTTPException) as ctx:
                auth.verify_supabase_token(token)
            self.assertEqual(ctx.exception.status_code, 503)

    def test_user_metadata_cannot_grant_mfa(self):
        token = _mint(
            self.priv, self.kid, sub=self.sub, sid=self.sid, issuer=self.issuer,
            aal="aal1", amr=[{"method": "password", "timestamp": int(time.time()) - 5}],
            extra={"user_metadata": {"aal": "aal2", "roles": ["administrator"], "mfa": True}},
        )
        with self._mock_http():
            with self.assertRaises(HTTPException) as ctx:
                auth.verify_supabase_token(token)
            self.assertEqual(ctx.exception.status_code, 403)

    def test_session_encryption_aad_and_key_validation(self):
        key = crypto.session_key()
        ct = crypto.encrypt_secret(key, b"super-secret-jwt", b"hash-a:session")
        self.assertNotIn(b"super-secret-jwt", ct)
        self.assertEqual(crypto.decrypt_secret(key, ct, b"hash-a:session"), b"super-secret-jwt")
        with self.assertRaises(ValueError):
            crypto.decrypt_secret(key, ct, b"hash-b:session")
        with patch.dict(os.environ, {"REVIEW_SESSION_KEY": "too-short"}):
            with self.assertRaises(HTTPException) as ctx:
                crypto.session_key()
            self.assertEqual(ctx.exception.status_code, 503)

    def test_qr_svg_is_data_uri_only_and_xss_safe(self):
        raw_svg = "<svg xmlns='http://www.w3.org/2000/svg'><rect/></svg>"
        safe = session._safe_qr_data_uri(raw_svg)
        self.assertTrue(safe and safe.startswith("data:image/svg+xml;base64,"))
        self.assertIsNone(session._safe_qr_data_uri("<script>alert(1)</script>"))
        self.assertIsNone(session._safe_qr_data_uri("https://evil.example/qr.svg"))

    def test_auth_mode_fails_closed_when_unconfigured_or_ambiguous(self):
        with patch.dict(os.environ, {"REVIEW_AUTH_MODE": "", "SUPABASE_URL": "", "REVIEW_INTROSPECTION_URL": ""}):
            with self.assertRaises(HTTPException) as ctx:
                auth.auth_mode()
            self.assertEqual(ctx.exception.status_code, 503)
        with patch.dict(os.environ, {
            "REVIEW_AUTH_MODE": "",
            "SUPABASE_URL": "https://proj.supabase.co",
            "REVIEW_INTROSPECTION_URL": "https://id.example/introspect",
        }):
            with self.assertRaises(HTTPException) as ctx:
                auth.auth_mode()
            self.assertEqual(ctx.exception.status_code, 503)
        with patch.dict(os.environ, {"REVIEW_AUTH_MODE": "none"}):
            with self.assertRaises(HTTPException) as ctx:
                auth.auth_mode()
            self.assertEqual(ctx.exception.status_code, 503)

    def test_supabase_url_rejects_http_paths_and_credentials(self):
        for bad in (
            "http://proj.supabase.co",
            "https://proj.supabase.co/auth/v1",
            "https://user:pass@proj.supabase.co",
            "https://proj.supabase.co?x=1",
        ):
            with patch.dict(os.environ, {"SUPABASE_URL": bad}):
                with self.assertRaises(HTTPException) as ctx:
                    auth.supabase_config()
                self.assertEqual(ctx.exception.status_code, 503)

    def test_bearer_rejects_oversized_and_missing_tokens_without_network(self):
        with patch.dict(os.environ, {"REVIEW_DATABASE_URL": "postgresql://unused@127.0.0.1:1/unused"}), \
             patch.object(auth, "_read_json", side_effect=AssertionError("should not call network")):
            self.assertEqual(
                asyncio.run(_asgi(
                    "GET", "/internal/v1/review-session",
                    headers=[(b"x-tracker-build", b"2"), (b"x-tracker-environment", b"demo")],
                ))[0],
                401,
            )
            self.assertEqual(
                asyncio.run(_asgi(
                    "GET", "/internal/v1/review-session",
                    headers=[
                        (b"x-tracker-build", b"2"),
                        (b"x-tracker-environment", b"demo"),
                        (b"authorization", b"Bearer " + b"a" * 9000),
                    ],
                ))[0],
                401,
            )

    def test_static_web_blocks_traversal_and_api_prefixes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "index.html").write_text("<html>ok</html>")
            (root / ".env").write_text("SECRET=1")
            with patch.dict(os.environ, {"STATIC_WEB_DIR": str(root)}):
                status, headers, body = asyncio.run(_asgi("GET", "/review"))
                self.assertEqual(status, 200)
                self.assertEqual(body, b"<html>ok</html>")
                self.assertEqual(headers[b"cache-control"], b"no-store")
                self.assertIn(b"frame-ancestors 'none'", headers[b"content-security-policy"])
                self.assertEqual(asyncio.run(_asgi("GET", "/.env"))[0], 404)
                self.assertEqual(asyncio.run(_asgi("GET", "/../etc/passwd"))[0], 404)
                self.assertEqual(asyncio.run(_asgi("GET", "/internal"))[0], 404)


class SupabaseDatabaseIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get("TEST_DATABASE_URL")
        if not cls.dsn:
            raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
        migrate(cls.dsn)
        with psycopg.connect(cls.dsn, autocommit=True) as db:
            db.execute("CREATE SCHEMA IF NOT EXISTS auth")
            db.execute("""
                CREATE TABLE IF NOT EXISTS auth.users (
                    id uuid PRIMARY KEY,
                    deleted_at timestamptz,
                    banned_until timestamptz
                );
                CREATE TABLE IF NOT EXISTS auth.mfa_factors (
                    id uuid PRIMARY KEY,
                    user_id uuid NOT NULL,
                    factor_type text NOT NULL,
                    status text NOT NULL
                );
                CREATE TABLE IF NOT EXISTS auth.sessions (
                    id uuid PRIMARY KEY,
                    user_id uuid NOT NULL,
                    aal text,
                    factor_id uuid,
                    not_after timestamptz
                );
            """)
            db.execute("""
                DO $$
                DECLARE r text;
                BEGIN
                    FOREACH r IN ARRAY ARRAY['anon','authenticated','service_role'] LOOP
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                            EXECUTE format('CREATE ROLE %I NOLOGIN', r);
                        END IF;
                    END LOOP;
                END;
                $$;
            """)
            db.execute(Path("backend/supabase/bootstrap.sql").read_text(), prepare=False)
            db.execute(Path("backend/review/grants.sql").read_text(), prepare=False)
            db.execute(Path("backend/publication/grants.sql").read_text(), prepare=False)
            db.execute(Path("backend/extraction/grants.sql").read_text(), prepare=False)
            db.execute(Path("backend/ingestion/grants.sql").read_text(), prepare=False)
            db.execute(Path("backend/operations/correction-grants.sql").read_text(), prepare=False)
            db.execute("""
                CREATE OR REPLACE FUNCTION evidence.supabase_session_active(p_user_id uuid, p_session_id uuid)
                RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
                    SELECT EXISTS (
                        SELECT 1 FROM auth.sessions s
                        JOIN auth.users u ON u.id = s.user_id
                        JOIN auth.mfa_factors f ON f.id = s.factor_id AND f.user_id = s.user_id
                        WHERE s.id = p_session_id AND s.user_id = p_user_id
                          AND s.aal::text = 'aal2'
                          AND (s.not_after IS NULL OR s.not_after > clock_timestamp())
                          AND s.factor_id IS NOT NULL
                          AND f.factor_type::text = 'totp' AND f.status::text = 'verified'
                          AND u.deleted_at IS NULL
                          AND (u.banned_until IS NULL OR u.banned_until <= clock_timestamp())
                    );
                $$;
                REVOKE ALL ON FUNCTION evidence.supabase_session_active(uuid, uuid) FROM PUBLIC;
                GRANT EXECUTE ON FUNCTION evidence.supabase_session_active(uuid, uuid) TO human_record_review;
            """)

    def setUp(self):
        auth.clear_jwks_cache()
        self.db = psycopg.connect(self.dsn, row_factory=dict_row, autocommit=True)
        self.addCleanup(self.db.close)
        self.issuer = "https://proj.supabase.co/auth/v1"
        self.kid = "kid-int-1"
        self.priv, self.jwk = _ec_keypair(self.kid)
        self.sub = uuid4()
        self.sid = uuid4()
        self.fid = uuid4()
        self.db.execute("INSERT INTO auth.users VALUES (%s, NULL, NULL)", (self.sub,))
        self.db.execute("INSERT INTO auth.mfa_factors VALUES (%s, %s, 'totp', 'verified')", (self.fid, self.sub))
        self.db.execute("INSERT INTO auth.sessions VALUES (%s, %s, 'aal2', %s, now()+interval '1 hour')",
                        (self.sid, self.sub, self.fid))
        self.actor = self.db.execute("""
            INSERT INTO evidence.review_principals (subject, roles, expires_at)
            VALUES (%s, '{reviewer}', now()+interval '1 day') RETURNING actor_id
            """, (str(self.sub),)).fetchone()["actor_id"]
        self.session_key = _b64url(os.urandom(32))
        self.env = patch.dict(os.environ, {
            "REVIEW_AUTH_MODE": "supabase",
            "SUPABASE_URL": "https://proj.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_testkey",
            "REVIEW_JWT_AUDIENCE": "authenticated",
            "REVIEW_SESSION_KEY": self.session_key,
            "REVIEW_WEB_ORIGIN": "https://record.example",
            "REVIEW_DATABASE_URL": self.dsn + "?options=-crole%3Dhuman_record_review",
            "READER_DATABASE_URL": self.dsn + "?options=-crole%3Dhuman_record_reader",
            "TRACKER_ENV": "demo",
            "TRACKER_MIN_SAFE_BUILD": "2",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def _headers(self, token=None, cookie=None, origin=None, workspace=False):
        h = [(b"x-tracker-build", b"2"), (b"x-tracker-environment", b"demo")]
        if token:
            h.append((b"authorization", f"Bearer {token}".encode()))
        if cookie:
            h.append((b"cookie", cookie))
        if origin:
            h.append((b"origin", origin.encode()))
        if workspace:
            h.append((b"x-review-workspace", b"1"))
        return h

    def _mock_auth(self, *, token_override=None, factors=None):
        jwks = {"keys": [self.jwk]}
        user = {
            "id": str(self.sub), "deleted_at": None, "banned_until": None,
            "factors": factors if factors is not None else [
                {"id": str(self.fid), "factor_type": "totp", "status": "verified"}
            ],
        }

        def handler(req, timeout=5, max_bytes=65536):
            if req.full_url.endswith("/.well-known/jwks.json"):
                return 200, jwks
            if req.full_url.endswith("/auth/v1/user"):
                return 200, user
            if "/auth/v1/token?grant_type=password" in req.full_url:
                t = _mint(self.priv, self.kid, sub=str(self.sub), sid=str(self.sid), issuer=self.issuer,
                          aal="aal1", amr=[{"method": "password", "timestamp": int(time.time()) - 5}])
                return 200, {"access_token": t}
            if req.full_url.endswith("/challenge"):
                return 200, {"id": str(uuid4())}
            if req.full_url.endswith("/verify"):
                t = token_override or _mint(self.priv, self.kid, sub=str(self.sub), sid=str(self.sid), issuer=self.issuer)
                return 200, {"access_token": t}
            if "/auth/v1/logout" in req.full_url:
                return 204, {}
            return 404, {}

        return patch.object(auth, "_read_json", side_effect=handler)

    def test_full_login_mfa_session_revocation_and_factor_unenroll(self):
        with self._mock_auth():
            status, headers, body = asyncio.run(_asgi("GET", "/review-auth/start"))
            self.assertEqual(status, 200)
            self.assertIn(b"frame-ancestors 'none'", headers[b"content-security-policy"])
            login_cookie = headers[b"set-cookie"].split(b";")[0]
            csrf = body.decode().split("name='csrf_token' value='")[1].split("'")[0]

            form = urlencode({"csrf_token": csrf, "email": "rev@example.org", "password": "pw"}).encode()
            hdrs = self._headers(cookie=login_cookie, origin="https://record.example") + [
                (b"content-type", b"application/x-www-form-urlencoded"),
            ]
            status, headers, _ = asyncio.run(_asgi("POST", "/review-auth/login", body=form, headers=hdrs))
            self.assertEqual(status, 303)
            self.assertEqual(headers[b"location"], b"/review-auth/mfa")
            mfa_cookie = headers[b"set-cookie"].split(b";")[0]

            status, _, mfa_body = asyncio.run(_asgi("GET", "/review-auth/mfa", headers=self._headers(cookie=mfa_cookie)))
            self.assertEqual(status, 200)
            mfa_csrf = mfa_body.decode().split("name='csrf_token' value='")[1].split("'")[0]

            verify_form = urlencode({"csrf_token": mfa_csrf, "code": "123456"}).encode()
            hdrs = self._headers(cookie=mfa_cookie, origin="https://record.example") + [
                (b"content-type", b"application/x-www-form-urlencoded"),
            ]
            status, headers, _ = asyncio.run(_asgi("POST", "/review-auth/mfa", body=verify_form, headers=hdrs))
            self.assertEqual(status, 303)
            self.assertEqual(headers[b"location"], b"https://record.example/review")
            session_cookie = headers[b"set-cookie"].split(b";")[0]
            self.assertIn(b"HttpOnly", headers[b"set-cookie"])
            self.assertIn(b"Secure", headers[b"set-cookie"])
            self.assertIn(b"SameSite=strict", headers[b"set-cookie"])

            # Authenticated reviewer read succeeds.
            status, _, _ = asyncio.run(_asgi(
                "GET", "/internal/v1/review-session",
                headers=self._headers(cookie=session_cookie, workspace=True),
            ))
            self.assertEqual(status, 200)

            # Unenrolling TOTP factor invalidates session immediately even while JWT & /user stay valid.
            self.db.execute("DELETE FROM auth.mfa_factors WHERE id = %s", (self.fid,))
            status, _, _ = asyncio.run(_asgi(
                "GET", "/internal/v1/review-session",
                headers=self._headers(cookie=session_cookie, workspace=True),
            ))
            self.assertEqual(status, 401)
            self.db.execute("INSERT INTO auth.mfa_factors VALUES (%s, %s, 'totp', 'verified')", (self.fid, self.sub))

            # Expired not_after invalidates session immediately.
            self.db.execute("UPDATE auth.sessions SET not_after = now() - interval '1 second' WHERE id = %s", (self.sid,))
            status, _, _ = asyncio.run(_asgi(
                "GET", "/internal/v1/review-session",
                headers=self._headers(cookie=session_cookie, workspace=True),
            ))
            self.assertEqual(status, 401)
            self.db.execute("UPDATE auth.sessions SET not_after = now() + interval '1 hour' WHERE id = %s", (self.sid,))

            # Logout immediately revokes both cookie and any copied bearer JWT via review_revoked_sessions.
            status, _, _ = asyncio.run(_asgi(
                "POST", "/review-auth/logout",
                headers=self._headers(cookie=session_cookie, origin="https://record.example", workspace=True),
            ))
            self.assertEqual(status, 204)
            bearer = _mint(self.priv, self.kid, sub=str(self.sub), sid=str(self.sid), issuer=self.issuer)
            self.assertEqual(
                asyncio.run(_asgi("GET", "/internal/v1/review-session", headers=self._headers(token=bearer)))[0],
                401,
            )

    def test_publication_stays_paused_and_least_privilege_enforced(self):
        self.assertTrue(self.db.execute("SELECT paused FROM evidence.publication_control").fetchone()["paused"])
        self.assertFalse(self.db.execute("SELECT has_schema_privilege('thr_reader_login', 'evidence', 'USAGE') AS u").fetchone()["u"])
        self.assertFalse(self.db.execute("SELECT has_table_privilege('thr_review_login', 'auth.sessions', 'SELECT') AS u").fetchone()["u"])
        self.assertFalse(self.db.execute("SELECT has_table_privilege('thr_review_login', 'evidence.review_revoked_sessions', 'DELETE') AS u").fetchone()["u"])

    def test_unprovisioned_user_blocked_and_csrf_enforced(self):
        other_sub = uuid4()
        other_sid = uuid4()
        self.db.execute("INSERT INTO auth.users VALUES (%s, NULL, NULL)", (other_sub,))
        self.db.execute("INSERT INTO auth.sessions VALUES (%s, %s, 'aal1', NULL, now()+interval '1 hour')",
                        (other_sid, other_sub))
        jwks = {"keys": [self.jwk]}
        def handler(req, timeout=5, max_bytes=65536):
            if req.full_url.endswith("/.well-known/jwks.json"):
                return 200, jwks
            if "/auth/v1/token?grant_type=password" in req.full_url:
                return 200, {"access_token": _mint(
                    self.priv, self.kid, sub=str(other_sub), sid=str(other_sid), issuer=self.issuer,
                    aal="aal1", amr=[{"method": "password", "timestamp": int(time.time()) - 5}],
                )}
            if "/auth/v1/logout" in req.full_url:
                return 204, {}
            raise AssertionError(f"Unprovisioned user must never hit {req.full_url}")

        with patch.object(auth, "_read_json", side_effect=handler):
            _, headers, body = asyncio.run(_asgi("GET", "/review-auth/start"))
            cookie = headers[b"set-cookie"].split(b";")[0]
            csrf = body.decode().split("name='csrf_token' value='")[1].split("'")[0]
            bad_csrf = urlencode({"csrf_token": "wrong", "email": "x@example.org", "password": "pw"}).encode()
            hdrs = self._headers(cookie=cookie, origin="https://record.example") + [
                (b"content-type", b"application/x-www-form-urlencoded"),
            ]
            self.assertEqual(asyncio.run(_asgi("POST", "/review-auth/login", body=bad_csrf, headers=hdrs))[0], 401)
            _, headers, body = asyncio.run(_asgi("GET", "/review-auth/start"))
            cookie = headers[b"set-cookie"].split(b";")[0]
            csrf = body.decode().split("name='csrf_token' value='")[1].split("'")[0]
            good_form = urlencode({"csrf_token": csrf, "email": "outsider@example.org", "password": "pw"}).encode()
            hdrs = self._headers(cookie=cookie, origin="https://record.example") + [
                (b"content-type", b"application/x-www-form-urlencoded"),
            ]
            self.assertEqual(asyncio.run(_asgi("POST", "/review-auth/login", body=good_form, headers=hdrs))[0], 403)

    def test_db_rate_limit_blocks_excess_login_attempts(self):
        with self._mock_auth():
            for _ in range(10):
                session._rate_limit("login_ip", "203.0.113.5", 10, 300)
            with self.assertRaises(HTTPException) as ctx:
                session._rate_limit("login_ip", "203.0.113.5", 10, 300)
            self.assertEqual(ctx.exception.status_code, 429)

    def test_ingestion_role_least_privilege(self):
        from backend.ingestion import monitor, queue, store

        ing_dsn = self.dsn + "?options=-crole%3Dhuman_record_ingestion"
        with psycopg.connect(ing_dsn, row_factory=dict_row) as ing:
            self.assertIsInstance(store.expire_permissions(ing), int)
            self.assertIsInstance(queue.schedule(ing), int)
            store.pause_source(ing, "nonexistent-source", "source_access_denied")
            for stmt in (
                "UPDATE evidence.source_registry SET state = 'active' WHERE source_id = 'x'",
                "SELECT 1 FROM reader.records",
                "SELECT 1 FROM evidence.review_principals",
                "SELECT 1 FROM evidence.review_sessions",
                "SELECT 1 FROM evidence.extraction_jobs",
            ):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with ing.transaction():
                        ing.execute(stmt)
        self.assertEqual(queue.work_once(ing_dsn), "idle")
        self.assertEqual(monitor.work_once(ing_dsn), "idle")
        # Worker CLI must fail closed without INGESTION_DATABASE_URL even when DATABASE_URL is set.
        from backend import ingest
        with patch.dict(os.environ, {"DATABASE_URL": self.dsn, "INGESTION_DATABASE_URL": ""}), \
             patch("sys.argv", ["ingest", "source-list"]):
            with self.assertRaises(SystemExit) as ctx:
                ingest.main()
            self.assertIn("INGESTION_DATABASE_URL", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
