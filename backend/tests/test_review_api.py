import asyncio
import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from backend.evaluation.evaluate import load_split
from backend.main import app
from backend.matching.evaluate import insert_account
from backend.migrate import migrate
from backend.review import auth


async def request(method, path, token, body=None, key=None, extra_headers=(), raw=False):
    messages = []
    from urllib.parse import urlsplit
    uri = urlsplit(path)
    headers = [(b"content-type", b"application/json"), *extra_headers]
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    if key:
        headers.append((b"idempotency-key", str(key).encode()))
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": json.dumps(body).encode() if body else b"", "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        messages.append(message)

    await app({"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
               "method": method, "path": uri.path, "raw_path": uri.path.encode(), "query_string": uri.query.encode(),
               "headers": headers, "scheme": "https", "server": ("test", 443), "client": ("test", 1),
               "root_path": "", "http_version": "1.1"}, receive, send)
    start = messages[0]
    data = b"".join(m.get("body", b"") for m in messages[1:])
    return (start["status"], dict(start["headers"]), data) if raw else (start["status"], json.loads(data))


class Response:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, size):
        return json.dumps(self.data).encode()


class ReviewAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get("TEST_DATABASE_URL")
        if not cls.dsn:
            raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
        migrate(cls.dsn)
        cls.docs = load_split("held_out")[0]
        with psycopg.connect(cls.dsn) as db:
            if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='human_record_review'").fetchone():
                db.execute("CREATE ROLE human_record_review NOLOGIN")
            db.execute(Path("backend/review/grants.sql").read_text(), prepare=False)

    def setUp(self):
        self.db = psycopg.connect(self.dsn, row_factory=dict_row, autocommit=True)
        self.addCleanup(self.db.close)
        self.token_prefix = uuid4().hex
        self.roles = {}
        for role, roles in (("first", ["reviewer"]), ("second", ["reviewer"]),
                            ("worker", ["worker"]), ("publisher", ["publisher"]), ("admin", ["administrator"])):
            subject = self.token_prefix + role
            self.roles[role] = self.db.execute("""
                INSERT INTO evidence.review_principals (subject,roles,expires_at)
                VALUES (%s,%s,now()+interval '1 day') RETURNING actor_id
                """, (subject, roles)).fetchone()["actor_id"]
        with self.db.transaction():
            self.policy = "review-fixture-" + uuid4().hex
            self.db.execute("""
                INSERT INTO evidence.policy_versions(version,rules,effective_on,reason,approved_by,approved_at)
                VALUES (%s,'{}','2000-01-01','Synthetic test','test',now())
                """, (self.policy,))
            self.db.execute("""
                INSERT INTO evidence.source_registry(source_id,organization,connector_type,policy_version,state,owner)
                VALUES (%s,'Fixture','fixture',%s,'active','test')
                """, (self.policy,self.policy))
            self.db.execute("""
                UPDATE evidence.source_registry SET retention_class='internal',retention_days=7,
                    public_citation_allowed=true WHERE source_id=%s
                """, (self.policy,))
            document = next(d for d in self.docs if d["gold"][0]["claim"]["scope"] == "aggregate"
                            and d["gold"][0]["claim"]["population"] == "civilian")
            self.ref, _ = insert_account(self.db, self.policy, document)
            version = self.db.execute("""
                SELECT v.version_id,v.document_id FROM evidence.document_versions v
                JOIN evidence.documents d USING(document_id) WHERE d.source_id=%s
                """, (self.policy,)).fetchone()
            self.version = version["version_id"]
            self.db.execute("UPDATE evidence.documents SET latest_version_id=%s WHERE document_id=%s",
                            (self.version, version["document_id"]))
            self.db.execute("INSERT INTO evidence.document_version_content (version_id,normalized_text) VALUES (%s,%s)",
                            (self.version, document["text"]))
            self.db.execute("""
                INSERT INTO evidence.ingestion_observations (version_id,generation,policy_version,screening,archive_status,screened_at)
                SELECT %s,ingestion_generation,policy_version,'screened','prohibited',now()
                FROM evidence.source_registry WHERE source_id=%s
                """, (self.version, self.policy))
            self.db.execute("""
                INSERT INTO evidence.review_policy(version) VALUES (%s) ON CONFLICT (singleton)
                DO UPDATE SET version=excluded.version,generation=gen_random_uuid()
                """, (self.policy,))
        self.path = f"/internal/reviews/{self.ref.claim_id}"
        self.tokens = {}
        for name in self.roles:
            self.tokens[name] = {"active": True, "iss": "https://id.example", "aud": "record", "client_id": "workspace",
                                 "exp": int(time.time())+600, "sub": self.token_prefix+name,
                                 "scope": "review:workspace", "amr": ["mfa"]}
        self.env = patch.dict(os.environ, {
            "REVIEW_DATABASE_URL": self.dsn + "?options=-crole%3Dhuman_record_review",
            "REVIEW_INTROSPECTION_URL": "https://id.example/introspect", "REVIEW_ISSUER": "https://id.example",
            "REVIEW_AUDIENCE": "record", "REVIEW_CLIENT_ID": "workspace",
            "REVIEW_INTROSPECTION_AUTHORIZATION": "Basic fixture",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.patcher = patch.object(auth, "build_opener")
        opener = self.patcher.start()
        self.addCleanup(self.patcher.stop)

        def provider(req, timeout):
            from urllib.parse import parse_qs
            return Response(self.tokens[parse_qs(req.data.decode())["token"][0]])
        opener.return_value.open.side_effect = provider

    def call(self, method, path, token="first", body=None, key=None, status=200):
        code, data = asyncio.run(request(method, path, token, body, key))
        self.assertEqual(code, status, data)
        return data

    def current(self):
        return self.call("GET", self.path)

    def input(self, current, **fields):
        return {"revision": current["claim"]["revision"], "input_hash": current["input_hash"],
                "preview_hash": current["preview_hash"], "reason": "faithful", **fields}

    def decision(self, current, action="approve", token="first", key=None, status=200):
        return self.call("POST", self.path+"/decision", token, self.input(
            current, action=action, expected_decision=current["review"]["latest_decision"]), key or uuid4(), status)

    def test_roles_mfa_revocation_and_receipt_retry(self):
        current = self.current()
        self.assertEqual(current["blockers"], [], current["refs"]["evidence"])
        for role in ("worker", "publisher", "admin"):
            self.decision(current, token=role, status=403)
        self.tokens["first"]["amr"] = ["pwd"]
        self.decision(current, status=403)
        self.tokens["first"]["amr"] = ["mfa"]
        key = uuid4()
        result = self.decision(current, key=key)
        self.assertTrue(result["review"]["eligible"])
        self.assertEqual(result, self.decision(current, key=key))
        self.assertEqual(result, self.call("GET", f"/internal/receipts/{key}"))
        self.call("GET", f"/internal/receipts/{key}", "second", status=404)
        self.decision(current, "reject", key=key, status=409)
        self.tokens["first"]["active"] = False
        self.decision(current, key=key, status=401)
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM evidence.review_decisions WHERE claim_id=%s",
                                        (self.ref.claim_id,)).fetchone()["n"], 1)
        audit = self.db.execute("SELECT reason, before_ref, after_ref FROM evidence.review_audit WHERE entity_id=%s",
                                (self.ref.claim_id,)).fetchall()
        self.assertNotIn(self.token_prefix, json.dumps(audit))
        self.assertTrue(any(a["reason"] == "role_required" for a in audit))

    def test_stale_edit_second_review_and_revoked_grant(self):
        current = self.current()
        self.decision(current)
        body = self.input(current, changes={"qualifier": "reviewed synthetic qualifier"})
        endpoint = f"/internal/claims/{self.ref.claim_id}/revisions"
        self.call("POST", endpoint, body=body, key=uuid4())
        self.call("POST", endpoint, body=body, key=uuid4(), status=409)
        self.decision(current, status=409)
        revised = self.current()
        self.assertEqual(revised["claim"]["revision"], 2)
        self.assertTrue(revised["requires_second"])
        self.assertFalse(self.decision(revised)["review"]["eligible"])
        revised = self.current()
        self.decision(revised, "second_approve", status=409)
        key = uuid4()
        approved = self.decision(revised, "second_approve", "second", key)
        self.assertTrue(approved["review"]["eligible"])
        self.assertEqual(approved, self.decision(revised, "second_approve", "second", key))
        self.db.execute("UPDATE evidence.review_principals SET roles='{}' WHERE actor_id=%s", (self.roles["second"],))
        self.assertFalse(self.current()["review"]["eligible"])

    def test_source_revocation_and_policy_change_invalidate_approval(self):
        current = self.current()
        self.decision(current)
        self.db.execute("UPDATE evidence.review_policy SET generation=gen_random_uuid()")
        self.assertFalse(self.current()["review"]["eligible"])
        self.decision(current, status=409)
        changed = self.current()
        self.decision(changed)
        self.db.execute("UPDATE evidence.source_registry SET public_citation_allowed=false WHERE source_id=%s", (self.policy,))
        changed = self.current()
        self.assertIn("evidence_unavailable", changed["blockers"])
        self.assertFalse(changed["review"]["eligible"])
        self.decision(changed, status=409)

    def test_safety_queue_and_incident_review_routes(self):
        current = self.current()
        flag = self.call("POST", self.path+"/flags", body=self.input(current, kind="safety"), key=uuid4())
        queue = self.call("GET", "/internal/reviews")
        self.assertEqual(queue["items"][0]["claim_id"], str(self.ref.claim_id))
        self.assertEqual(queue["items"][0]["reason"], "safety")
        flagged = self.current()
        self.assertIn("open_review_flag", flagged["blockers"])
        self.decision(flagged, status=409)
        self.call("POST", self.path+"/flags", body=self.input(flagged, kind="safety", resolve=flag["flag_id"]), key=uuid4())
        current = self.current()
        self.call("POST", f"/internal/claims/{self.ref.claim_id}/revisions", body=self.input(
            current, changes={"scope": "incident"}), key=uuid4())
        current = self.current()
        match = self.call("POST", self.path+"/match", body=self.input(current, action="create"), key=uuid4())
        current = self.current()
        span = current["refs"]["evidence"][0]["span_id"]
        self.call("POST", self.path+"/lineage", body=self.input(current, span_id=span, origin_id=str(uuid4()),
            dependency="original_reporting", expected_review=None), key=uuid4())
        current = self.current()
        incident = current["refs"]["incident"]
        self.assertEqual(incident["incident_id"], match["incident_id"])
        self.call("POST", self.path+"/assessment", body=self.input(current, incident={
            "incident_id": incident["incident_id"], "revision": incident["revision"]}), key=uuid4())
        current = self.current()
        self.assertEqual(current["preview"]["support"], "single_origin")
        self.assertEqual(current["blockers"], [])
        self.assertFalse(self.decision(current)["review"]["eligible"])

    def test_admin_policy_and_access_operations(self):
        current = self.current()
        self.decision(current)
        body = {"version": self.policy, "expected_generation": current["refs"]["policy"]["generation"],
                "reason": "policy_change"}
        key = uuid4()
        self.call("POST", "/internal/review-policy", body=body, key=key, status=403)
        result = self.call("POST", "/internal/review-policy", "admin", body, key)
        self.assertEqual(result, self.call("GET", f"/internal/receipts/{key}", "admin"))
        self.assertFalse(self.current()["review"]["eligible"])
        self.call("POST", "/internal/review-policy", "admin", body, uuid4(), status=409)
        grant = self.db.execute("SELECT grant_version FROM evidence.review_principals WHERE actor_id=%s",
                                (self.roles["first"],)).fetchone()["grant_version"]
        self.call("POST", "/internal/review-access", "admin", {
            "subject": self.token_prefix+"first", "roles": [], "expires_at": "2099-01-01T00:00:00Z",
            "expected_grant": str(grant), "reason": "access_change"}, uuid4())
        self.call("GET", self.path, status=403)

    def test_concurrent_edits_cannot_overwrite(self):
        current = self.current()
        endpoint = f"/internal/claims/{self.ref.claim_id}/revisions"
        bodies = [self.input(current, changes={"qualifier": value}) for value in ("first edit", "second edit")]

        def submit(body):
            return asyncio.run(request("POST", endpoint, "first", body, uuid4()))

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, bodies))
        self.assertEqual(sorted(code for code, _ in results), [200, 409])
        self.assertEqual(self.current()["claim"]["revision"], 2)

    def test_hold_and_explicit_secondary_request(self):
        current = self.current()
        body = self.input(current, action="hold", expected_decision=None, next_action="check_source")
        held = self.call("POST", self.path+"/decision", body=body, key=uuid4())
        self.assertEqual(held["review"]["next_action"], "check_source")
        current = self.current()
        requested = self.decision(current, "request_second")
        self.assertEqual(requested["review"]["next_action"], "second_review")
        current = self.current()
        self.assertTrue(current["requires_second"])
        self.assertFalse(self.decision(current)["review"]["eligible"])

    def test_browser_oauth_state_cookie_and_revocation(self):
        from urllib.parse import parse_qs, urlsplit
        from backend.review import session

        with patch.dict(os.environ, {
            "REVIEW_WEB_ORIGIN": "https://record.example",
            "REVIEW_AUTHORIZE_URL": "https://id.example/authorize",
            "REVIEW_TOKEN_URL": "https://id.example/token",
            "REVIEW_TOKEN_AUTHORIZATION": "Basic fixture",
        }), patch.object(session, "_exchange", return_value="first") as exchange:
            status, headers, _ = asyncio.run(request("GET", "/review-auth/start", None, raw=True))
            self.assertEqual(status, 303)
            query = parse_qs(urlsplit(headers[b"location"].decode()).query)
            self.assertEqual(query["code_challenge_method"], ["S256"])
            login_cookie = headers[b"set-cookie"].split(b";")[0]
            state = query["state"][0]
            path = f"/review-auth/callback?code=fixture&state={state}"
            self.assertEqual(asyncio.run(request("GET", path, None, raw=True))[0], 401)
            status, returned, _ = asyncio.run(request("GET", path, None, extra_headers=[(b"cookie", login_cookie)], raw=True))
            self.assertEqual(status, 303)
            self.assertEqual(returned[b"location"], b"https://record.example/#/review")
            self.assertIn(b"HttpOnly", returned[b"set-cookie"])
            self.assertIn(b"Secure", returned[b"set-cookie"])
            self.assertIn(b"SameSite=strict", returned[b"set-cookie"])
            self.assertNotIn(b"first", returned[b"set-cookie"])
            cookie = returned[b"set-cookie"].split(b";")[0]
            self.assertEqual(asyncio.run(request("GET", path, None, extra_headers=[(b"cookie", login_cookie)], raw=True))[0], 401)
            exchange.assert_called_once()
            browser = [(b"cookie", cookie), (b"x-review-workspace", b"1")]
            self.assertEqual(asyncio.run(request("GET", "/internal/review-session", None, extra_headers=browser))[0], 200)
            self.assertEqual(asyncio.run(request("GET", "/internal/review-session", None, extra_headers=browser[:1]))[0], 403)
            wrong_origin = browser + [(b"origin", b"https://untrusted.example")]
            self.assertEqual(asyncio.run(request("POST", "/review-auth/logout", None, extra_headers=wrong_origin))[0], 403)
            self.tokens["first"]["active"] = False
            self.assertEqual(asyncio.run(request("GET", "/internal/review-session", None, extra_headers=browser))[0], 401)
            self.tokens["first"]["active"] = True
            correct_origin = browser + [(b"origin", b"https://record.example")]
            self.assertEqual(asyncio.run(request("POST", "/review-auth/logout", None, extra_headers=correct_origin, raw=True))[0], 204)
            self.assertEqual(asyncio.run(request("GET", "/internal/review-session", None, extra_headers=browser))[0], 401)
