import asyncio
import csv
import json
import os
import subprocess
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from statistics import quantiles
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.evaluation.evaluate import load_split
from backend.extraction.worker import manual_draft
from backend.ingest import execute as ingest
from backend.ingestion.feed import IngestionError
from backend.ingestion import monitor
from backend.ingestion.store import load_source, manual_import
from backend.main import app
from backend.matching.evaluate import insert_account
from backend.migrate import migrate
from backend.review import auth
from backend.publication.reconcile import reconcile
from backend.operations.metrics import report


async def request(method, path, token, body=None, key=None, extra_headers=(), raw=False,
                  build="2", environment="demo"):
    messages = []
    from urllib.parse import urlsplit
    uri = urlsplit(path)
    headers = [(b"content-type", b"application/json"), *extra_headers]
    if build is not None:
        headers.append((b"x-tracker-build", build.encode()))
    if environment is not None:
        headers.append((b"x-tracker-environment", environment.encode()))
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
    def __init__(self, data, status=200):
        self.data = data
        self.status = status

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
            if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='human_record_reader'").fetchone():
                db.execute("CREATE ROLE human_record_reader NOLOGIN")
            db.execute(Path("backend/publication/grants.sql").read_text(), prepare=False)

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
        self.path = f"/internal/v1/reviews/{self.ref.claim_id}"
        self.tokens = {}
        for name in self.roles:
            self.tokens[name] = {"active": True, "iss": "https://id.example", "aud": "record", "client_id": "workspace",
                                 "exp": int(time.time())+600, "sub": self.token_prefix+name,
                                 "scope": "review:workspace", "amr": ["mfa"]}
        self.env = patch.dict(os.environ, {
            "TRACKER_ENV": "demo", "TRACKER_MIN_SAFE_BUILD": "2",
            "REVIEW_DATABASE_URL": self.dsn + "?options=-crole%3Dhuman_record_review",
            "READER_DATABASE_URL": self.dsn + "?options=-crole%3Dhuman_record_reader",
            "REVIEW_INTROSPECTION_URL": "https://id.example/introspect", "REVIEW_ISSUER": "https://id.example",
            "REVIEW_AUDIENCE": "record", "REVIEW_CLIENT_ID": "workspace",
            "REVIEW_INTROSPECTION_AUTHORIZATION": "Basic fixture",
            "REVIEW_SESSION_KEY": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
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

    def test_client_policy_fences_legacy_builds_and_release_environments(self):
        with patch.dict(os.environ, {"TRACKER_ENV": "staging", "TRACKER_MIN_SAFE_BUILD": "3"}):
            status, policy = asyncio.run(request("GET", "/v1/compatibility", None, build=None))
            self.assertEqual((status, policy), (200, {
                "api_version": "1", "environment": "staging", "minimum_build": 3,
            }))
            for build in (None, "1", "2", "2.1", "0" * 100):
                status, headers, body = asyncio.run(request(
                    "GET", "/v1/incidents", None, raw=True, build=build, environment="staging"))
                self.assertEqual(status, 426)
                self.assertEqual(json.loads(body)["minimum_build"], 3)
                self.assertEqual(headers[b"cache-control"], b"no-store")
            self.assertEqual(asyncio.run(request(
                "GET", "/v1/incidents", None, build="3", environment="production"))[0], 409)
            self.assertEqual(asyncio.run(request(
                "POST", "/internal/v1/publications", "publisher", build="2", environment="staging"))[0], 426)
            self.assertEqual(asyncio.run(request(
                "POST", "/internal/publications", "publisher", build="3", environment="staging"))[0], 426)
            self.assertEqual(asyncio.run(request(
                "POST", "/internal/v1/publications", "publisher", build="3", environment="demo"))[0], 409)
            status, headers, _ = asyncio.run(request(
                "GET", "/internal/v1/review-session", "first", build="3", environment="staging", raw=True))
            self.assertEqual(status, 200)
            self.assertEqual(headers[b"x-tracker-api-version"], b"1")
            self.assertEqual(headers[b"x-tracker-environment"], b"staging")
            self.assertEqual(asyncio.run(request(
                "GET", "/internal/v1/review-session", None, build="3", environment="staging"))[0], 401)
        with patch.dict(os.environ, {"TRACKER_MIN_SAFE_BUILD": "broken"}):
            self.call("GET", "/v1/incidents", None, status=503)
            self.call("GET", "/internal/v1/review-session", "first", status=503)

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
        self.assertEqual(result, self.call("GET", f"/internal/v1/receipts/{key}"))
        self.call("GET", f"/internal/v1/receipts/{key}", "second", status=404)
        self.decision(current, "reject", key=key, status=409)
        self.tokens["first"]["active"] = False
        self.decision(current, key=key, status=401)
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM evidence.review_decisions WHERE claim_id=%s",
                                        (self.ref.claim_id,)).fetchone()["n"], 1)
        audit = self.db.execute("SELECT reason, before_ref, after_ref FROM evidence.review_audit WHERE entity_id=%s",
                                (self.ref.claim_id,)).fetchall()
        self.assertNotIn(self.token_prefix, json.dumps(audit))
        self.assertTrue(any(a["reason"] == "role_required" for a in audit))

    def test_translation_review_requires_distinct_qualified_reviewers(self):
        from argparse import Namespace

        from backend.translation import stage

        original_excerpt = "al menos dos personas"
        translated_excerpt = "at least two people"
        original_prefix = "Río Luna. "
        translated_prefix = "Luna River. "
        with self.db.transaction():
            pair_id = stage(
                self.db, self.policy, "synthetic-report", "es",
                ("Ri\u0301o Luna. " + original_excerpt + ".").encode(),
                (translated_prefix + translated_excerpt + ".").encode(),
                (len(original_prefix), len(original_prefix + original_excerpt)),
                (len(translated_prefix), len(translated_prefix + translated_excerpt)),
                "Rio Luna", "none",
            )
        path = f"/internal/v1/translations/{pair_id}"
        self.call("GET", path, None, status=401)
        self.call("GET", path, status=403)
        self.db.execute("""
            INSERT INTO evidence.translation_qualifications (actor_id,source_language,grant_version,expires_at)
            SELECT actor_id,'es',grant_version,now()+interval '1 hour'
            FROM evidence.review_principals WHERE actor_id=ANY(%s)
            """, ([self.roles[name] for name in ("first", "second", "worker")],))
        self.call("GET", path, "worker", status=403)
        detail = self.call("GET", path)
        self.assertEqual((detail["source_language"], detail["target_language"]), ("es", "en"))
        self.assertEqual(detail["transliteration"], "Rio Luna")
        self.assertEqual(detail["original"]["text"], original_excerpt)
        self.assertEqual(detail["translated"]["text"], translated_excerpt)
        self.assertEqual(detail["original"]["start_offset"], len(original_prefix))
        self.assertEqual(detail["translated"]["end_offset"], len(translated_prefix + translated_excerpt))
        self.assertNotEqual(detail["original"]["version_id"], detail["translated"]["version_id"])
        body = dict.fromkeys(("meaning", "qualifiers", "source_dependence", "comparability", "transliteration"), "pass")
        body["reason"] = "faithful"
        key = uuid4()
        self.call("POST", path+"/review", body={**body, "extra": True}, key=key, status=422)
        first = self.call("POST", path+"/review", body=body, key=key)
        self.assertEqual(first["outcome"], "pass")
        self.assertEqual(first, self.call("POST", path+"/review", body=body, key=key))
        self.call("POST", path+"/review", body=body, key=uuid4(), status=409)
        self.assertEqual(self.call("GET", path)["status"], "pending")
        second = self.call("POST", path+"/review", "second", body, uuid4())
        self.assertEqual(second["outcome"], "pass")
        self.assertNotEqual(first["review_id"], second["review_id"])
        self.assertEqual(self.call("GET", path)["status"], "evaluation_passed")
        with self.db.transaction():
            held = stage(self.db, self.policy, "synthetic-qualifier", "es", b"casi dos", b"two",
                         (0, 8), (0, 3), None, "wording")
        held_path = f"/internal/v1/translations/{held}"
        outcome = self.call("POST", held_path+"/review", body={**body, "qualifiers": "uncertain",
                                                             "reason": "insufficient_evidence"}, key=uuid4())
        self.assertEqual(outcome["outcome"], "hold")
        self.assertEqual(self.call("GET", held_path)["status"], "held")
        for name in ("original", "translated"):
            with self.subTest(span=name):
                with self.assertRaises(psycopg.IntegrityError), self.db.transaction():
                    self.db.execute("""
                        INSERT INTO evidence.claim_evidence (claim_id,claim_revision,span_id,relationship)
                        VALUES (%s,1,%s,'supports')
                        """, (self.ref.claim_id, detail[name]["span_id"]))
        self.db.execute("UPDATE evidence.review_principals SET expires_at=now()+interval '1 hour' WHERE actor_id=%s",
                        (self.roles["second"],))
        self.call("GET", path, "second", status=403)
        self.assertNotEqual(self.call("GET", path)["status"], "evaluation_passed")
        ingest(self.dsn, Namespace(command="pause-source", source_id=self.policy, reason="operator_pause"))
        self.call("GET", path, status=403)
        self.assertEqual(ingest(self.dsn, Namespace(command="purge-expired", source_id=self.policy)), 4)
        self.assertIsNone(self.db.execute("SELECT 1 FROM evidence.translation_transliterations WHERE pair_id=%s",
                                          (pair_id,)).fetchone())

    def test_translation_staging_holds_unsupported_language_and_missing_span(self):
        from backend.translation import stage

        for language, bounds, reason in (("ar", (0, 4), "unsupported_language"),
                                         ("es", (3, 3), "invalid_translation_span"),
                                         ("es", (0, 999), "invalid_translation_span")):
            with self.subTest(language=language, bounds=bounds):
                with self.assertRaises(IngestionError) as failure, self.db.transaction():
                    stage(self.db, self.policy, "synthetic-invalid", language, b"caso", b"case",
                          bounds, (0, 4), None, "none")
                self.assertEqual(failure.exception.code, reason)

    def test_stale_edit_second_review_and_revoked_grant(self):
        current = self.current()
        self.decision(current)
        body = self.input(current, changes={"qualifier": "reviewed synthetic qualifier"})
        endpoint = f"/internal/v1/claims/{self.ref.claim_id}/revisions"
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
        queue = self.call("GET", "/internal/v1/reviews")
        self.assertEqual(queue["items"][0]["claim_id"], str(self.ref.claim_id))
        self.assertEqual(queue["items"][0]["reason"], "safety")
        flagged = self.current()
        self.assertIn("open_review_flag", flagged["blockers"])
        self.decision(flagged, status=409)
        self.call("POST", self.path+"/flags", body=self.input(flagged, kind="safety", resolve=flag["flag_id"]), key=uuid4())
        current = self.current()
        self.call("POST", f"/internal/v1/claims/{self.ref.claim_id}/revisions", body=self.input(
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
        self.call("POST", "/internal/v1/review-policy", body=body, key=key, status=403)
        result = self.call("POST", "/internal/v1/review-policy", "admin", body, key)
        self.assertEqual(result, self.call("GET", f"/internal/v1/receipts/{key}", "admin"))
        self.assertFalse(self.current()["review"]["eligible"])
        self.call("POST", "/internal/v1/review-policy", "admin", body, uuid4(), status=409)
        grant = self.db.execute("SELECT grant_version FROM evidence.review_principals WHERE actor_id=%s",
                                (self.roles["first"],)).fetchone()["grant_version"]
        self.call("POST", "/internal/v1/review-access", "admin", {
            "subject": self.token_prefix+"first", "roles": [], "expires_at": "2099-01-01T00:00:00Z",
            "expected_grant": str(grant), "reason": "access_change"}, uuid4())
        self.call("GET", self.path, status=403)

    def test_concurrent_edits_cannot_overwrite(self):
        current = self.current()
        endpoint = f"/internal/v1/claims/{self.ref.claim_id}/revisions"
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
            self.assertEqual(asyncio.run(request("GET", "/internal/v1/review-session", None, extra_headers=browser))[0], 200)
            self.assertEqual(asyncio.run(request("GET", "/internal/v1/review-session", None, extra_headers=browser[:1]))[0], 403)
            wrong_origin = browser + [(b"origin", b"https://untrusted.example")]
            self.assertEqual(asyncio.run(request("POST", "/review-auth/logout", None, extra_headers=wrong_origin))[0], 403)
            self.tokens["first"]["active"] = False
            self.assertEqual(asyncio.run(request("GET", "/internal/v1/review-session", None, extra_headers=browser))[0], 401)
            self.tokens["first"]["active"] = True
            correct_origin = browser + [(b"origin", b"https://record.example")]
            self.assertEqual(asyncio.run(request("POST", "/review-auth/logout", None, extra_headers=correct_origin, raw=True))[0], 204)
            self.assertEqual(asyncio.run(request("GET", "/internal/v1/review-session", None, extra_headers=browser))[0], 401)


    def publication_policy(self, *, citation=True, unsafe=False, public_url=None,
                           reporting_window=None, approved_region=None):
        current = self.current()
        claim = current["claim"]
        version = "pub-" + uuid4().hex
        metadata = {"label": "Reviewed synthetic report", "publisher": "Fictional publisher",
                    "version_ref": "Reviewed reference A", "published_on": None}
        if unsafe:
            metadata["label"] = "https://restricted.example/private-title"
        if public_url is not None:
            metadata["public_url"] = public_url
        config = {"enabled": True, "approved_text": [claim[k] for k in (
            "qualifier", "population_detail", "scope_detail", "event_date_note") if claim[k]],
            "citations": {str(self.version): metadata} if citation else {}}
        region = approved_region or claim["coarse_region"]
        if region:
            config["approved_text"].append(region)
        rules = {"publication": config}
        if reporting_window is not None:
            rules["reporting_window"] = reporting_window
        self.db.execute("""
            INSERT INTO evidence.policy_versions(version,rules,effective_on,reason,approved_by,approved_at)
            VALUES (%s,%s,'2000-01-01','Synthetic publication policy','test',now())
            """, (version, Jsonb(rules)))
        generation = self.db.execute("SELECT generation FROM evidence.review_policy").fetchone()["generation"]
        self.call("POST", "/internal/v1/review-policy", "admin", {
            "version": version, "expected_generation": str(generation), "reason": "policy_change"}, uuid4())
        return self.current()

    def publish_body(self, current):
        publication = current["publication_detail"]
        return self.input(current, claim_id=current["claim"]["claim_id"],
                          publication_hash=publication["hash"] or "0"*64,
                          expected_revision=publication["revision"])

    def release(self):
        current = self.publication_policy()
        self.assertIsNotNone(current["preview"]["public_account"], current["publication_detail"])
        self.decision(current)
        current = self.current()
        body = self.publish_body(current)
        key = uuid4()
        result = self.call("POST", "/internal/v1/publications", "publisher", body, key)
        self.assertEqual(result, self.call("POST", "/internal/v1/publications", "publisher", body, key))
        self.assertEqual(result, self.call("GET", f"/internal/v1/receipts/{key}", "publisher"))
        return result, body

    def export_fixture(self):
        region = '=1+2,"district"'
        self.call("POST", f"/internal/v1/claims/{self.ref.claim_id}/revisions", body=self.input(
            self.current(), changes={"coarse_region": region, "event_start": "2024-06-15",
                                     "event_end": "2024-06-15", "event_date_precision": "day"}), key=uuid4())
        current = self.publication_policy()
        self.decision(current)
        current = self.current()
        if current["requires_second"]:
            self.decision(current, "second_approve", "second")
        result = self.call("POST", "/internal/v1/publications", "publisher",
                           self.publish_body(self.current()), uuid4())
        query = urlencode({"region": region, "from": "2024-06-01", "to": "2024-06-30"})
        return result, region, f"/internal/v1/exports?{query}"

    def approve_export(self, region, token="publisher"):
        approval_id = uuid4()
        self.db.execute("""
            INSERT INTO evidence.export_approvals (approval_id,actor_id,region,starts_on,ends_on,expires_at)
            VALUES (%s,%s,%s,'2024-06-01','2024-06-30',clock_timestamp()+interval '30 minutes')
            """, (approval_id, self.roles[token], region))
        return approval_id

    def test_restricted_export_authorization_formula_safe_columns_and_withdrawal(self):
        self.db.execute("UPDATE evidence.review_principals SET roles='{administrator,publisher}' WHERE actor_id=%s",
                        (self.roles["admin"],))
        publication, region, endpoint = self.export_fixture()
        self.call("POST", endpoint, None, status=401)
        self.call("POST", endpoint, "publisher", status=403)
        self.approve_export(region, "first")
        self.call("POST", endpoint, "first", status=403)
        self.approve_export(region, "admin")
        approval = self.approve_export(region)
        self.call("POST", endpoint + "&q=anything", "publisher", status=422)
        self.call("POST", endpoint.replace("2024-06-01", "2024-05-31"), "publisher", status=403)

        created = self.call("POST", endpoint, "publisher", status=201)
        self.assertEqual(created["rows"], 1)
        download = f"/internal/v1/exports/{created['export_id']}"
        self.call("GET", download, "admin", status=404)
        status, headers, body = asyncio.run(request("GET", download, "publisher", raw=True))
        self.assertEqual(status, 200, body)
        self.assertTrue(headers[b"content-type"].startswith(b"text/csv"))
        self.assertTrue(headers[b"content-disposition"].startswith(b"attachment;"))
        self.assertEqual(headers[b"cache-control"], b"no-store")
        csv_rows = csv.DictReader(body.decode("utf-8").splitlines())
        rows = list(csv_rows)
        self.assertEqual(csv_rows.fieldnames, [
            "export_schema_version", "methodology_version", "public_id", "revision", "region",
            "event_start", "event_end", "event_precision", "harm_types", "support_labels", "contention_labels",
        ])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["export_schema_version"], "1")
        self.assertEqual(rows[0]["public_id"], publication["public_id"])
        self.assertEqual(rows[0]["revision"], str(publication["revision"]))
        self.assertEqual(rows[0]["methodology_version"], created["methodology_version"])
        self.assertEqual(rows[0]["region"], "'" + region)
        self.assertEqual(rows[0]["event_start"], "2024-06-15")
        self.assertNotIn(str(approval).encode(), body)
        self.assertNotIn(str(self.ref.claim_id).encode(), body)
        self.assertNotIn(b"Reviewed synthetic report", body)

        public_id = publication["public_id"]
        self.call("POST", f"/internal/v1/publications/{public_id}/withdraw", "admin",
                  {"expected_revision": publication["revision"], "reason": "safety"}, uuid4())
        self.call("GET", download, "publisher", status=410)
        self.call("POST", endpoint, "publisher", status=404)

    def test_restricted_export_rate_limit_and_manual_revocation(self):
        _, region, endpoint = self.export_fixture()
        self.approve_export(region)
        created = self.call("POST", endpoint, "publisher", status=201)
        download = f"/internal/v1/exports/{created['export_id']}"
        for _ in range(4):
            status, _, body = asyncio.run(request("GET", download, "publisher", raw=True))
            self.assertEqual(status, 200, body)
        status, headers, body = asyncio.run(request("GET", download, "publisher", raw=True))
        self.assertEqual(status, 429, body)
        self.assertGreater(int(headers[b"retry-after"]), 0)
        status, _, body = asyncio.run(request("DELETE", download, "publisher", raw=True))
        self.assertEqual((status, body), (204, b""))
        self.call("GET", download, "publisher", status=410)

    def test_restricted_export_fences_revisions_and_rejects_overfull_scope(self):
        publication, region, endpoint = self.export_fixture()
        approval = self.approve_export(region)
        created = self.call("POST", endpoint, "publisher", status=201)
        public_id = publication["public_id"]
        with self.db.transaction():
            self.db.execute("""
                INSERT INTO reader.snapshots (public_id,revision,payload)
                SELECT public_id,revision+1,jsonb_set(payload,'{revision}',to_jsonb(revision+1))
                FROM reader.snapshots WHERE public_id=%s AND revision=%s
                """, (public_id, publication["revision"]))
            self.db.execute("UPDATE reader.records SET revision=revision+1 WHERE public_id=%s", (public_id,))
        self.call("GET", f"/internal/v1/exports/{created['export_id']}", "publisher", status=410)
        current = self.call("POST", endpoint, "publisher", status=201)

        # Populate exactly one row beyond the disclosure limit with sanitized projection fixtures.
        self.db.execute("""
            WITH clones AS (
                INSERT INTO reader.records(public_id,revision,valid_until)
                SELECT 'r_' || lpad(n::text,16,'0'), r.revision, r.valid_until
                FROM reader.records r CROSS JOIN generate_series(1,20) n WHERE r.public_id=%s
                RETURNING public_id,revision
            )
            INSERT INTO reader.snapshots (public_id,revision,payload)
            SELECT c.public_id,c.revision,jsonb_set(s.payload,'{summary,id}',to_jsonb(c.public_id))
            FROM clones c JOIN reader.snapshots s ON s.public_id=%s AND s.revision=c.revision
            """, (public_id, public_id))
        self.call("POST", endpoint, "publisher", status=409)
        self.db.execute("UPDATE evidence.export_approvals SET revoked_at=clock_timestamp() WHERE approval_id=%s",
                        (approval,))
        self.call("GET", f"/internal/v1/exports/{current['export_id']}", "publisher", status=410)

    def test_restricted_export_download_fences_concurrent_withdrawal(self):
        from backend.publication import exports
        from backend.publication.store import withdraw

        publication, region, endpoint = self.export_fixture()
        self.approve_export(region)
        created = self.call("POST", endpoint, "publisher", status=201)
        download = f"/internal/v1/exports/{created['export_id']}"
        read_methodology = exports.current_methodology

        def withdraw_before_fence(db):
            # The download already holds a serializable snapshot from its authorization query.
            with psycopg.connect(self.dsn, row_factory=dict_row) as writer:
                withdraw(writer, publication["public_id"], publication["revision"])
            return read_methodology(db)

        with patch.object(exports, "current_methodology", side_effect=withdraw_before_fence):
            self.call("GET", download, "publisher", status=409)
        self.call("GET", download, "publisher", status=410)

    def test_publish_projection_roles_receipt_and_withdrawal_despite_pause(self):
        current = self.publication_policy(public_url="https://example.org/reviewed-report")
        body = self.publish_body(current)
        for token in ("first", "worker", "admin"):
            self.call("POST", "/internal/v1/publications", token, body, uuid4(), 403)
        self.call("POST", "/internal/v1/publications", "publisher", body, uuid4(), 409)
        self.decision(current)
        self.call("POST", "/internal/v1/publications", "publisher", body, uuid4(), 409)
        current = self.current()
        body = self.publish_body(current)
        preview = self.call("GET", f"/internal/v1/publications/preview/{self.ref.claim_id}", "publisher")
        self.assertEqual(preview["publication_detail"]["hash"], body["publication_hash"])
        self.assertNotIn("refs", preview)
        self.call("GET", self.path, "publisher", status=403)
        self.call("POST", "/internal/v1/publications", "publisher", {**body, "publication_hash": "0"*64}, uuid4(), 409)
        key = uuid4()
        result = self.call("POST", "/internal/v1/publications", "publisher", body, key)
        self.assertEqual(result, self.call("POST", "/internal/v1/publications", "publisher", body, key))
        public_id = result["public_id"]
        path = f"/v1/incidents/{public_id}"
        detail = self.call("GET", path, None)
        self.assertEqual(detail["summary"]["id"], public_id)
        self.assertEqual(detail["citations"][0]["public_url"], "https://example.org/reviewed-report")
        self.assertEqual(detail["accounts"], preview["publication_detail"]["preview"]["accounts"])
        self.assertNotIn(str(self.ref.claim_id), json.dumps(detail))
        self.assertNotIn(str(self.version), json.dumps(detail))
        from contracts.generate_reader import SCHEMAS, verify
        verify(SCHEMAS["IncidentDetail"], detail, "live projection")
        page = self.call("GET", "/v1/incidents?limit=1", None)
        self.assertEqual([x["id"] for x in page["items"]], [public_id])
        self.call("GET", f"/v1/incidents/{self.ref.claim_id}", None, status=404)
        self.call("GET", "/v1/incidents?span_id=secret", None, status=422)
        self.call("GET", "/v1/incidents?limit=500", None, status=422)
        self.call("GET", "/v1/incidents?limit=1&limit=2", None, status=422)
        methodology = self.call("GET", "/v1/methodology", None)
        self.assertIn("English-only", methodology["coverage"])
        status, headers, _ = asyncio.run(request("GET", path, None, raw=True))
        self.assertEqual(status, 200)
        self.assertEqual(headers[b"cache-control"], b"no-store")
        with psycopg.connect(os.environ["READER_DATABASE_URL"]) as reader:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                reader.execute("SELECT * FROM evidence.claim_revisions")
        with psycopg.connect(os.environ["READER_DATABASE_URL"]) as reader:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                reader.execute("SELECT * FROM reader.snapshots")
        pause = self.call("GET", "/internal/v1/publication-control", "admin")
        self.call("POST", "/internal/v1/publication-control", "admin", {
            "paused": True, "expected_generation": pause["generation"], "reason": "safety"}, uuid4())
        self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(self.current()), uuid4(), 409)
        withdraw_key = uuid4()
        withdrawn = self.call("POST", f"/internal/v1/publications/{public_id}/withdraw", "admin", {
            "expected_revision": 1, "reason": "safety"}, withdraw_key)
        self.assertEqual(withdrawn["state"], "withdrawn")
        self.assertEqual(withdrawn, self.call("GET", f"/internal/v1/receipts/{withdraw_key}", "admin"))
        self.assertEqual(self.call("GET", path, None, status=410)["code"], "withdrawn")
        self.assertEqual(self.call("GET", "/v1/incidents", None)["items"], [])
        self.assertEqual(self.db.execute("SELECT count(*) n FROM evidence.publication_outbox WHERE public_id=%s",
                                        (public_id,)).fetchone()["n"], 2)
        self.assertEqual(self.db.execute("SELECT payload FROM reader.snapshots WHERE public_id=%s",
                                        (public_id,)).fetchone()["payload"], detail)
        # Keep the global pause isolated from subsequent tests.
        self.db.execute("UPDATE evidence.publication_control SET paused=false")
        self.assertIn("renewed_approval_required", self.current()["publication_detail"]["blockers"])
        self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(self.current()), uuid4(), 409)

    def test_source_change_revokes_before_outbox_delivery(self):
        result, body = self.release()
        public_id = result["public_id"]
        self.db.execute("UPDATE evidence.documents SET citation_unavailable=true WHERE latest_version_id=%s",
                        (self.version,))
        self.assertEqual(self.call("GET", f"/v1/incidents/{public_id}", None, status=410)["code"], "withdrawn")
        self.assertEqual(self.call("GET", "/v1/incidents", None)["items"], [])
        self.call("POST", "/internal/v1/publications", "publisher", body, uuid4(), 409)
        self.assertEqual(self.db.execute("SELECT action FROM evidence.publication_outbox WHERE public_id=%s ORDER BY event_id",
                                        (public_id,)).fetchall(), [{"action": "publish"}, {"action": "withdraw"}])
        # Failed delivery rolls back its acknowledgement; the read path stays withdrawn.
        with self.assertRaises(RuntimeError):
            with psycopg.connect(os.environ["REVIEW_DATABASE_URL"]) as worker:
                self.assertGreater(reconcile(worker), 0)
                raise RuntimeError("controlled delivery failure")
        self.assertEqual(self.call("GET", f"/v1/incidents/{public_id}", None, status=410)["code"], "withdrawn")
        with psycopg.connect(os.environ["REVIEW_DATABASE_URL"]) as worker:
            self.assertGreater(reconcile(worker), 0)
            self.assertEqual(reconcile(worker), 0)
        with patch.dict(os.environ, {"READER_DATABASE_URL": ""}):
            self.assertEqual(self.call("GET", f"/v1/incidents/{public_id}", None, status=503)["code"], "unavailable")

    def test_reporting_window_requires_matching_policy_and_publishes_neutral_region(self):
        corpus = Path("backend/evaluation/corpus/reporting_window")
        document = next(doc for doc in load_split("held_out", corpus)[0] if doc["scope"] == "aggregate")
        region = "Approved reporting area"
        source_label = "Fernwake District"
        scope = {
            "id": "additional-conflict-2025-q3", "language": "en", "enabled": True,
            "starts_on": "2025-07-01", "ends_on": "2025-09-30", "sources": [self.policy],
            "regions": {region: {"aliases": [source_label, "Competing district label"], "minimum_count": 5}},
            "approval_ref": "synthetic-test-approval",
        }
        source_policy = "scope-" + uuid4().hex
        with self.db.transaction():
            self.db.execute("""
                INSERT INTO evidence.policy_versions(version,rules,effective_on,reason,approved_by,approved_at)
                VALUES (%s,%s,'2000-01-01','Synthetic scope','test',now())
                """, (source_policy, Jsonb({"reporting_window": scope})))
            self.db.execute("""
                UPDATE evidence.source_registry SET connector_type='manual',policy_version=%s,
                    allowed_content_types=ARRAY['text/plain'],max_bytes=4096,
                    approved_by='test',reviewed_at=now(),permission_reference='Synthetic only'
                WHERE source_id=%s
                """, (source_policy, self.policy))
            self.version, reason = manual_import(self.db, load_source(self.db, self.policy), document["id"],
                                                 document["text"].encode(), "en", date(2025, 9, 26))
            self.assertIsNone(reason)
            self.ref, _ = insert_account(self.db, source_policy, document, place=source_label, version_id=self.version)
        self.path = f"/internal/v1/reviews/{self.ref.claim_id}"

        blocked = self.publication_policy()
        self.assertIn("reporting_window_policy_required", blocked["publication_detail"]["blockers"])
        self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(blocked), uuid4(), 409)
        self.assertIsNone(self.db.execute("SELECT 1 FROM evidence.publication_subjects WHERE subject_id=%s",
                                          (self.ref.claim_id,)).fetchone())

        current = self.publication_policy(reporting_window=scope, approved_region=region)
        self.decision(current)
        ready = self.current()
        self.assertEqual(ready["publication_detail"]["blockers"], [])
        result = self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(ready), uuid4())
        public_id = result["public_id"]
        self.addCleanup(self.call, "POST", f"/internal/v1/publications/{public_id}/withdraw", "admin",
                        {"expected_revision": 1, "reason": "safety"}, uuid4())
        detail = self.call("GET", f"/v1/incidents/{public_id}", None)
        self.assertEqual(detail["summary"]["region"], region)
        self.assertNotIn(source_label, json.dumps(detail))
        coverage = self.call("GET", "/v1/methodology", None)["coverage"]
        self.assertIn(scope["starts_on"], coverage)
        self.assertIn(scope["ends_on"], coverage)
        self.assertIn("may differ from earlier windows", coverage)
        self.assertIn("do not measure changes in harm", coverage)

    def test_monitored_source_change_deletion_and_permission_revocation(self):
        from argparse import Namespace

        url = "https://source.example/synthetic-report"
        first = b"Through 2025-06-10, 10 civilians were injured."
        corrected = b"Through 2025-06-10, 12 civilians were injured."
        self.db.execute("""
            UPDATE evidence.source_registry SET connector_type='manual',
                allowed_content_types=ARRAY['text/plain'], approved_hosts=ARRAY['source.example'],
                max_bytes=4096,min_poll_interval_seconds=60,approved_by='Synthetic approver',
                reviewed_at=clock_timestamp(),permission_reference='Synthetic test permission',
                permission_expires_at=clock_timestamp()+interval '2 hours',owner='Synthetic editor'
            WHERE source_id=%s
            """, (self.policy,))

        def draft(body):
            with self.db.transaction():
                version, reason = manual_import(self.db, load_source(self.db, self.policy),
                                                "MONITOR-FIXTURE", body, "en", citation=url)
                self.assertIsNone(reason)
                job = self.db.execute("SELECT job_id FROM evidence.extraction_jobs WHERE version_id=%s",
                                      (version,)).fetchone()["job_id"]
                monitor.register(self.db, load_source(self.db, self.policy), "MONITOR-FIXTURE")
            text = body.decode()
            self.assertEqual(manual_draft(self.dsn, job, json.dumps({"spans": [
                {"start": 0, "end": len(text), "quote": text}]}).encode()), "done")
            claim = self.db.execute("SELECT claim_id FROM evidence.extraction_candidates WHERE job_id=%s",
                                    (job,)).fetchone()["claim_id"]
            self.version = version
            self.path = f"/internal/v1/reviews/{claim}"
            return claim, version

        def publish():
            self.decision(self.publication_policy(public_url=url))
            current = self.current()
            if current["requires_second"]:
                self.decision(current, action="second_approve", token="second")
            result = self.call("POST", "/internal/v1/publications", "publisher",
                               self.publish_body(self.current()), uuid4())
            return result["public_id"], f"/v1/incidents/{result['public_id']}"

        def due():
            self.db.execute("UPDATE evidence.source_registry SET next_poll_at=now() WHERE source_id=%s", (self.policy,))
            self.db.execute("""
                UPDATE evidence.citation_monitors SET next_check_at=now()
                WHERE document_id IN (SELECT document_id FROM evidence.documents WHERE source_id=%s)
                """, (self.policy,))

        def check(result, expected):
            due()
            with patch.object(monitor, "fetch_content", side_effect=result if isinstance(result, Exception) else None,
                              return_value=result) as fetch:
                self.assertEqual(monitor.work_once(self.dsn), expected)
                fetch.assert_called_once_with(url, ["source.example"], {"text/plain"}, 4096)

        claim, version = draft(first)
        public_id, path = publish()
        record = self.db.execute("""
            SELECT r.valid_until,s.permission_expires_at FROM reader.records r CROSS JOIN evidence.source_registry s
            WHERE r.public_id=%s AND s.source_id=%s
            """, (public_id, self.policy)).fetchone()
        self.assertEqual(record["valid_until"], record["permission_expires_at"])
        check(first, "available")
        with patch.object(monitor, "fetch_content") as fetch:
            self.assertEqual(monitor.work_once(self.dsn), "idle")
            fetch.assert_not_called()
        self.call("GET", path, None)
        check(corrected, "changed")
        self.call("GET", path, None, status=410)
        captured = self.db.execute("""
            SELECT d.latest_version_id,v.content_sha256,o.screening
            FROM evidence.documents d JOIN evidence.document_versions v ON v.version_id=d.latest_version_id
            JOIN evidence.ingestion_observations o USING(version_id)
            WHERE d.source_id=%s AND d.canonical_reference='MONITOR-FIXTURE'
            """, (self.policy,)).fetchone()
        self.assertNotEqual(captured["latest_version_id"], version)
        self.assertEqual(captured["screening"], "pending")
        self.assertIsNone(self.db.execute("SELECT 1 FROM evidence.document_version_content WHERE version_id=%s",
                                          (captured["latest_version_id"],)).fetchone())
        self.call("GET", "/internal/v1/source-health", "worker", status=403)
        self.call("GET", "/internal/v1/source-health", None, status=401)
        health = self.call("GET", "/internal/v1/source-health?after="+self.policy[:-1])
        row = next(item for item in health["items"] if item["source_id"] == self.policy)
        self.assertEqual(row["owner"], "Synthetic editor")
        self.assertGreaterEqual(row["unchecked_or_unhealthy_documents"], 1)
        jobs = self.call("GET", f"/internal/v1/source-followups?source_id={self.policy}", "admin")["items"]
        changed = next(j for j in jobs if j["reason"] == "source_version_changed")
        self.assertEqual(changed["owner"], "Synthetic editor")
        links = self.call("GET", f"/internal/v1/source-followups/{changed['job_id']}/claims")["items"]
        self.assertIn({"claim_id": str(claim), "claim_revision": 1, "version_id": str(version),
                       "latest_revision": 1}, links)
        self.assertIn("evidence_unavailable", self.current()["blockers"])
        self.assertEqual(ingest(self.dsn, Namespace(command="complete-followup", job_id=changed["job_id"])),
                         "followup_completed")
        self.assertNotIn(changed["job_id"], [j["job_id"] for j in self.call(
            "GET", f"/internal/v1/source-followups?source_id={self.policy}")["items"]])

        second, new_version = draft(corrected)
        self.assertEqual(new_version, captured["latest_version_id"])
        _, corrected_path = publish()
        check(IngestionError("source_unavailable"), "source_unavailable")
        self.call("GET", corrected_path, None, status=410)
        check(corrected, "available")
        self.call("GET", corrected_path, None, status=410)
        self.assertTrue(self.db.execute("""
            SELECT citation_unavailable FROM evidence.documents WHERE latest_version_id=%s
            """, (new_version,)).fetchone()["citation_unavailable"])
        deletion = next(j for j in self.call(
            "GET", f"/internal/v1/source-followups?source_id={self.policy}")["items"] if j["reason"] == "citation_unavailable")
        self.assertIn(str(second), [link["claim_id"] for link in self.call(
            "GET", f"/internal/v1/source-followups/{deletion['job_id']}/claims")["items"]])
        check(IngestionError("source_access_denied"), "source_access_denied")
        self.assertEqual(self.db.execute("SELECT state FROM evidence.source_registry WHERE source_id=%s",
                                         (self.policy,)).fetchone()["state"], "paused")
        ingest(self.dsn, Namespace(command="pause-source", source_id=self.policy, reason="permission_revoked"))
        history = self.db.execute("""
            SELECT settings->>'state' AS state,settings->>'pause_reason' AS reason,
                settings->>'public_citation_allowed' AS citation FROM evidence.source_policy_history
            WHERE source_id=%s ORDER BY generation
            """, (self.policy,)).fetchall()
        self.assertEqual(history[-1], {"state": "paused", "reason": "permission_revoked", "citation": "false"})
        due()
        with patch.object(monitor, "fetch_content") as fetch:
            self.assertEqual(monitor.work_once(self.dsn), "idle")
            fetch.assert_not_called()

    def test_publication_requires_safe_version_citation_and_second_review(self):
        for citation, unsafe, url in ((False, False, None), (True, True, None),
                                      (True, False, "https://example.org/private?token=secret"),
                                      (True, False, "https://host.internal/report")):
            current = self.publication_policy(citation=citation, unsafe=unsafe, public_url=url)
            self.decision(current)
            current = self.current()
            self.assertTrue(current["review"]["eligible"])
            self.assertIsNone(current["publication_detail"]["preview"])
            self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(current), uuid4(), 409)
        current = self.publication_policy()
        self.call("POST", f"/internal/v1/claims/{self.ref.claim_id}/revisions", body=self.input(
            current, changes={"qualifier": None}), key=uuid4())
        current = self.current()
        self.assertTrue(current["requires_second"])
        self.decision(current)
        current = self.current()
        self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(current), uuid4(), 409)
        self.decision(current, action="second_approve", token="second")
        current = self.current()
        result = self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(current), uuid4())
        self.db.execute("UPDATE evidence.review_principals SET roles='{}' WHERE actor_id=%s", (self.roles["second"],))
        self.call("GET", f"/v1/incidents/{result['public_id']}", None, status=410)

    def test_staffed_corrections_private_rate_limited_and_require_fresh_review(self):
        path = "/v1/corrections"
        self.assertFalse(self.call("GET", path, None)["enabled"])
        body = {"public_id": "r_0000000000000000", "description": "Synthetic private report", "urgent": True}
        self.call("POST", path, None, body, uuid4(), 503)
        if not self.db.execute("SELECT 1 FROM pg_roles WHERE rolname='human_record_intake'").fetchone():
            self.db.execute("CREATE ROLE human_record_intake NOLOGIN")
        self.db.execute(Path("backend/operations/correction-grants.sql").read_text(), prepare=False)
        self.db.execute("DELETE FROM evidence.correction_limits")
        config = {"CORRECTION_DATABASE_URL": self.dsn + "?options=-crole%3Dhuman_record_intake",
                  "CORRECTION_INTAKE_UNTIL": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
        with patch.dict(os.environ, config):
            self.assertFalse(self.call("GET", path, None)["enabled"])
            self.call("POST", path, None, body, uuid4(), 503)
            self.db.execute("""
                UPDATE evidence.review_principals SET roles=array_append(roles,'moderator')
                WHERE actor_id=ANY(%s)
                """, ([self.roles["first"], self.roles["second"]],))
            public, _ = self.release()
            record = f"/v1/incidents/{public['public_id']}"
            body["public_id"] = public["public_id"]
            self.assertTrue(self.call("GET", path, None)["enabled"])
            for description, status in (("<script>alert(1)</script>", 422), ("a"*9000, 413)):
                self.call("POST", path, None, {**body, "description": description}, uuid4(), status)
            self.call("POST", path, None, {**body, "contact": "example.invalid"}, uuid4(), 422)
            key = uuid4()
            result = self.call("POST", path, None, body, key, 202)
            self.assertEqual(set(result), {"reference"})
            self.assertEqual(result, self.call("POST", path, None, body, key, 202))
            self.call("POST", path, None, {**body, "urgent": False}, key, 409)
            self.call("GET", path + "/" + result["reference"], None, status=404)
            with psycopg.connect(config["CORRECTION_DATABASE_URL"]) as intake:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    intake.execute("SELECT description FROM evidence.corrections")
            self.db.execute("""
                UPDATE evidence.correction_limits
                SET bucket=date_trunc('minute',clock_timestamp())+interval '1 minute', attempts=10 WHERE urgent
                """)
            self.call("POST", path, None, body, uuid4(), 429)
            self.call("POST", path, None, {**body, "urgent": False}, uuid4(), 202)

        queue = "/internal/v1/corrections"
        detail = queue + "/" + result["reference"]
        self.call("GET", detail, "publisher", status=403)
        self.call("GET", detail, None, status=401)
        self.assertNotIn(result["reference"], {r["reference"] for r in self.call("GET", queue+"?urgent=false")})
        self.assertIn(result["reference"], {r["reference"] for r in self.call("GET", queue+"?urgent=true")})
        self.assertEqual(self.call("GET", detail)["description"], body["description"])
        self.assertNotIn(body["description"], json.dumps(self.call("GET", record, None)))
        moderate = {"action": "withhold", "reason": "safety", "expected_revision": public["revision"]}
        self.call("POST", detail, "first", {**moderate, "expected_revision": 2}, uuid4(), 409)
        key = uuid4()
        receipt = self.call("POST", detail, "first", moderate, key)
        self.assertEqual(receipt, self.call("GET", f"/internal/v1/receipts/{key}", "first"))
        self.assertIsNotNone(self.call("GET", detail)["acknowledged_at"])
        self.call("GET", record, None, status=410)
        current = self.current()
        self.assertIn("correction_pending", current["publication_detail"]["blockers"])
        self.assertIn("open_review_flag", current["blockers"])
        flag = current["refs"]["flags"][0]["flag_id"]
        self.call("POST", self.path+"/flags", body=self.input(current, kind="correction", resolve=flag), key=uuid4())
        self.call("POST", detail, "first", {"action": "close", "reason": "correction", "disposition": "corrected"}, uuid4())
        self.assertIsNone(self.call("GET", detail)["description"])
        current = self.current()
        self.decision(current)
        current = self.current()
        self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(current), uuid4(), 409)
        self.decision(current, action="second_approve", status=409)
        self.decision(current, action="second_approve", token="second")
        self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(self.current()), uuid4())
        updated = self.call("GET", record, None)
        self.assertEqual(updated["history"][-1]["note"], "Record reviewed after a correction request")
        self.assertNotIn(body["description"], json.dumps(updated))
        self.assertFalse(self.db.execute("""
            SELECT 1 FROM evidence.review_audit WHERE entity_id=%s AND after_ref::text LIKE %s
            """, (result["reference"], "%" + body["description"] + "%")).fetchone())
        self.db.execute("UPDATE evidence.review_principals SET expires_at=clock_timestamp() WHERE actor_id=%s",
                        (self.roles["second"],))
        with patch.dict(os.environ, config):
            self.assertFalse(self.call("GET", path, None)["enabled"])
            self.call("POST", path, None, body, uuid4(), 503)

    def test_replacement_after_reapproval_and_methodology_revision(self):
        result, _ = self.release()
        path = f"/v1/incidents/{result['public_id']}"
        current = self.current()
        self.call("POST", f"/internal/v1/claims/{self.ref.claim_id}/revisions", body=self.input(
            current, changes={"qualifier": None}), key=uuid4())
        self.call("GET", path, None, status=410)
        current = self.current()
        self.decision(current)
        self.decision(self.current(), action="second_approve", token="second")
        replaced = self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(self.current()), uuid4())
        self.assertEqual(replaced["public_id"], result["public_id"])
        self.assertEqual(replaced["revision"], 2)
        self.assertEqual(self.call("GET", path, None)["revision"], 2)
        self.publication_policy()
        self.call("GET", path, None, status=410)

    def test_demo_fixture_lifecycle_and_quarantined_restore(self):
        from argparse import Namespace
        from psycopg.conninfo import make_conninfo

        self.db.execute("""
            UPDATE evidence.source_registry SET allowed_content_types=ARRAY['text/plain'],
                public_citation_allowed=true, external_processing_allowed=false WHERE source_id=%s
            """, (self.policy,))
        latencies = []

        def draft(count):
            text = f"Through 2025-06-10, {count} civilians were injured."
            with self.db.transaction():
                version, reason = manual_import(self.db, load_source(self.db, self.policy),
                                                "SYN-DEMO", text.encode(), "en")
                self.assertIsNone(reason)
                job = self.db.execute("SELECT job_id FROM evidence.extraction_jobs WHERE version_id=%s",
                                      (version,)).fetchone()["job_id"]
            raw = json.dumps({"spans": [{"start": 0, "end": len(text), "quote": text}]}).encode()
            self.assertEqual(manual_draft(self.dsn, job, raw), "done")
            claim = self.db.execute("SELECT claim_id FROM evidence.extraction_candidates WHERE job_id=%s",
                                    (job,)).fetchone()["claim_id"]
            self.version = version
            self.path = f"/internal/v1/reviews/{claim}"
            return claim, version

        def publish(count):
            current = self.publication_policy()
            self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(current), uuid4(), 409)
            self.decision(current)
            current = self.current()
            if current["requires_second"]:
                self.decision(current, action="second_approve", token="second")
            current = self.current()
            result = self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(current), uuid4())
            path = f"/v1/incidents/{result['public_id']}"
            started = time.monotonic()
            detail = self.call("GET", path, None)
            latencies.append((time.monotonic() - started) * 1000)
            self.assertEqual(detail["accounts"][0]["reported"]["lower"], count)
            self.assertTrue(detail["citations"])
            self.assertEqual(len(detail["accounts"][0]["citation_ids"]), 1)
            self.assertNotIn(str(self.version), json.dumps(detail))
            return result, path

        first_claim, first_version = draft(10)
        first, old_path = publish(10)
        affected = self.db.execute("""
            SELECT public_id FROM evidence.publication_dependencies WHERE kind='version' AND reference=%s
            """, (str(first_version),)).fetchall()
        self.assertIn({"public_id": first["public_id"]}, affected)
        corrected_claim, corrected_version = draft(12)
        self.assertNotEqual(first_version, corrected_version)
        self.assertNotEqual(first_claim, corrected_claim)
        for item in affected:
            self.call("GET", f"/v1/incidents/{item['public_id']}", None, status=410)
        corrected, corrected_path = publish(12)
        self.assertEqual(self.call("GET", old_path, None, status=410)["code"], "withdrawn")
        self.assertEqual([item["id"] for item in self.call("GET", "/v1/incidents", None)["items"]],
                         [corrected["public_id"]])

        backup_dir = os.environ.get("DEMO_BACKUP_DIR")
        if backup_dir:
            from backend.translation import stage

            translation_pair = stage(self.db, self.policy, "restore-translation", "fr", b"deux", b"two",
                                     (0, 4), (0, 3), "deux", "none")
            self.db.execute("""
                INSERT INTO evidence.translation_qualifications (actor_id,grant_version,source_language,expires_at)
                SELECT actor_id,grant_version,'fr',now()+interval '1 hour'
                FROM evidence.review_principals WHERE actor_id=%s
                """, (self.roles["first"],))
            fixture_reference = self.db.execute("""
                INSERT INTO evidence.corrections(retry_key,public_id,description,urgent)
                VALUES (%s,%s,'Synthetic private restore probe',true) RETURNING reference
                """, (uuid4(), corrected["public_id"])).fetchone()["reference"]
            export_approval = self.approve_export("Synthetic restore region")
            export_id = uuid4()
            self.db.execute("""
                INSERT INTO evidence.restricted_exports
                    (export_id,approval_id,methodology_version,record_revisions,generated_at,expires_at)
                SELECT %s,%s,payload->>'version',%s,now(),now()+interval '15 minutes'
                FROM reader.methodology
                """, (export_id, export_approval, Jsonb({corrected["public_id"]: corrected["revision"]})))
            archive = Path(backup_dir) / "before-withdrawal.gpg"
            started = time.monotonic()
            subprocess.run(["backend/operations/backup.sh", str(archive),
                            os.environ["DEMO_BACKUP_RECIPIENT"]], check=True)
            backup_seconds = time.monotonic() - started

        pause = self.call("GET", "/internal/v1/publication-control", "admin")
        paused = self.call("POST", "/internal/v1/publication-control", "admin", {
            "paused": True, "expected_generation": pause["generation"], "reason": "safety"}, uuid4())
        self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(self.current()), uuid4(), 409)
        self.call("POST", f"/internal/v1/publications/{corrected['public_id']}/withdraw", "admin", {
            "expected_revision": corrected["revision"], "reason": "safety"}, uuid4())
        self.call("GET", corrected_path, None, status=410)
        ingest(self.dsn, Namespace(command="pause-source", source_id=self.policy, reason="operator_pause"))
        with self.assertRaisesRegex(IngestionError, "source_inactive"):
            manual_import(self.db, load_source(self.db, self.policy), "SYN-DEMO", b"new", "en")
        self.assertEqual(self.call("GET", "/v1/incidents", None)["items"], [])
        self.call("POST", "/internal/v1/publication-control", "admin", {
            "paused": False, "expected_generation": paused["generation"], "reason": "safety"}, uuid4(), 409)
        self.db.execute("UPDATE evidence.publication_control SET paused=false")
        self.assertTrue(self.db.execute("""
            SELECT 1 FROM evidence.review_audit WHERE after_ref->>'public_id'=%s
            """, (corrected["public_id"],)).fetchone())
        with psycopg.connect(os.environ["REVIEW_DATABASE_URL"]) as worker:
            while reconcile(worker):
                pass
        metrics = report(self.db)
        self.assertGreaterEqual(metrics["queue"]["measured_jobs"], 1)
        self.assertGreaterEqual(metrics["reviewed_items"], 2)
        if backup_dir:
            target = "demo_restored"
            started = time.monotonic()
            subprocess.run(["backend/operations/restore.sh", str(archive), target], check=True)
            recovery_seconds = time.monotonic() - started
            restored_dsn = make_conninfo(self.dsn, dbname=target)
            with psycopg.connect(restored_dsn, row_factory=dict_row) as recovered:
                self.assertTrue(recovered.execute("SELECT paused FROM evidence.publication_control").fetchone()["paused"])
                self.assertEqual(recovered.execute("SELECT count(*) AS n FROM reader.current_records WHERE payload IS NOT NULL").fetchone()["n"], 0)
                self.assertEqual(recovered.execute("SELECT count(*) AS n FROM evidence.source_registry WHERE state='active'").fetchone()["n"], 0)
                self.assertEqual(recovered.execute("SELECT count(*) AS n FROM evidence.review_principals WHERE cardinality(roles)>0").fetchone()["n"], 0)
                self.assertIsNone(recovered.execute("SELECT description FROM evidence.corrections WHERE reference=%s",
                                                   (fixture_reference,)).fetchone()["description"])
                self.assertEqual(recovered.execute("""
                    SELECT a.revoked_at IS NOT NULL AS approval_revoked,
                           e.revoked_at IS NOT NULL AS export_revoked
                    FROM evidence.restricted_exports e JOIN evidence.export_approvals a USING (approval_id)
                    WHERE e.export_id=%s AND a.approval_id=%s
                    """, (export_id, export_approval)).fetchone(), {"approval_revoked": True, "export_revoked": True})
                self.assertIsNotNone(recovered.execute("""
                    SELECT revoked_at FROM evidence.translation_qualifications WHERE actor_id=%s AND source_language='fr'
                    """, (self.roles["first"],)).fetchone()["revoked_at"])
                self.assertIsNone(recovered.execute("""
                    SELECT 1 FROM evidence.translation_transliterations WHERE pair_id=%s
                    """, (translation_pair,)).fetchone())
                self.assertIsNone(recovered.execute("""
                    SELECT 1 FROM evidence.translation_pairs t JOIN evidence.evidence_spans s
                      ON s.span_id IN (t.original_span_id,t.translated_span_id)
                    JOIN evidence.document_version_content p USING (version_id) WHERE t.pair_id=%s
                    """, (translation_pair,)).fetchone())
                self.assertTrue(recovered.execute("SELECT 1 FROM evidence.review_audit WHERE action='restore_quarantine'").fetchone())
                self.assertEqual(recovered.execute("SELECT count(*) AS n FROM evidence.publication_outbox WHERE reconciled_at IS NULL AND action='withdraw'").fetchone()["n"], 2)
                while reconcile(recovered):
                    pass
                self.assertEqual(recovered.execute("SELECT count(*) AS n FROM evidence.publication_outbox WHERE reconciled_at IS NULL").fetchone()["n"], 0)
                # Explicitly grant the reader view on the isolated test database to probe the API.
                recovered.execute(Path("backend/publication/grants.sql").read_text(), prepare=False)
            reader_dsn = make_conninfo(restored_dsn, options="-crole=human_record_reader")
            with patch.dict(os.environ, {"READER_DATABASE_URL": reader_dsn}):
                self.call("GET", corrected_path, None, status=410)
                self.call("GET", old_path, None, status=410)
                self.call("GET", "/v1/incidents", None, status=503)
            print("DEMO_EVIDENCE", json.dumps({
                "backup_seconds": round(backup_seconds, 2), "quarantine_seconds": round(recovery_seconds, 2),
                "reader_probe_count": len(latencies),
                "reader_probe_p95_ms": round(quantiles(latencies, n=100, method="inclusive")[94], 2),
                "metrics": metrics,
            }, default=str))


    def test_concurrent_publication_and_source_revocation(self):
        current = self.publication_policy()
        self.decision(current)
        body = self.publish_body(self.current())

        def publish():
            return asyncio.run(request("POST", "/internal/v1/publications", "publisher", body, uuid4()))

        def revoke():
            with psycopg.connect(self.dsn) as db:
                db.execute("UPDATE evidence.documents SET citation_unavailable=true WHERE latest_version_id=%s",
                           (self.version,))

        with ThreadPoolExecutor(max_workers=2) as pool:
            release, revocation = pool.submit(publish), pool.submit(revoke)
            revocation.result()
            status, result = release.result()
        self.assertIn(status, (200, 409), result)
        if status == 200:
            self.call("GET", f"/v1/incidents/{result['public_id']}", None, status=410)
        self.assertEqual(self.call("GET", "/v1/incidents", None)["items"], [])
        self.call("POST", "/internal/v1/publications", "publisher", body, uuid4(), 409)


    def test_bounded_filter_cursor_and_targeted_claim_withdrawal(self):
        current = self.publication_policy()
        self.decision(current)
        first = self.call("POST", "/internal/v1/publications", "publisher", self.publish_body(self.current()), uuid4())
        # A separate fixture claim links the same version; a claim-specific correction must not withdraw it.
        second_id = uuid4()
        self.db.execute("""
            INSERT INTO evidence.claim_revisions(claim_id,policy_version,harm_type,population,scope,value_kind,
                lower_bound,upper_bound,original_expression,event_start,event_date_precision)
            VALUES (%s,%s,'injured','civilian','aggregate','exact',2,2,'2','2024-06-15','approximate')
            """, (second_id, self.policy))
        self.db.execute("""
            INSERT INTO evidence.claim_evidence SELECT %s,1,span_id,relationship
            FROM evidence.claim_evidence WHERE claim_id=%s AND claim_revision=1
            """, (second_id, self.ref.claim_id))
        second_path = f"/internal/v1/reviews/{second_id}"
        current = self.call("GET", second_path)
        self.call("POST", second_path+"/decision", body=self.input(
            current, action="approve", expected_decision=None), key=uuid4())
        second = self.call("POST", "/internal/v1/publications", "publisher",
                           self.publish_body(self.call("GET", second_path)), uuid4())
        dated = self.call("GET", "/v1/incidents?from=2024-01-01&to=2024-12-31&harm_type=injured", None)
        self.assertEqual([item["id"] for item in dated["items"]], [second["public_id"]])
        page = self.call("GET", "/v1/incidents?limit=1", None)
        self.assertIsNotNone(page["next_cursor"])
        following = self.call("GET", "/v1/incidents?limit=1&cursor="+page["next_cursor"], None)
        self.assertEqual({page["items"][0]["id"], following["items"][0]["id"]},
                         {first["public_id"], second["public_id"]})
        self.assertIsNone(following["next_cursor"])
        self.call("GET", "/v1/incidents?harm_type=injured&cursor="+page["next_cursor"], None, status=422)
        filtered = self.call("GET", "/v1/incidents?harm_type=injured&limit=2", None)
        self.assertIn(second["public_id"], {row["id"] for row in filtered["items"]})
        self.call("POST", self.path+"/flags", body=self.input(self.current(), kind="correction"), key=uuid4())
        self.call("GET", f"/v1/incidents/{first['public_id']}", None, status=410)
        self.call("GET", f"/v1/incidents/{second['public_id']}", None)
        self.assertEqual([row["id"] for row in self.call("GET", "/v1/incidents", None)["items"]],
                         [second["public_id"]])
