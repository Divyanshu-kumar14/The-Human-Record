import os
import socket
import unittest
from datetime import date
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.ingestion import feed, monitor, queue, store
from backend.migrate import migrate

RSS = b"""<rss version="2.0"><channel><language>en</language><item>
    <guid>synthetic-one</guid><title>Fixture</title>
    <pubDate>Sun, 02 Jan 2000 09:00:00 -0500</pubDate>
    <description>At least 10 civilians were injured.</description>
    </item></channel></rss>"""


class FeedTests(unittest.TestCase):
    def test_xml_is_bounded_and_metadata_is_conservative(self):
        item, = feed.parse_feed(RSS)
        self.assertEqual(item.published_on, date(2000, 1, 2))
        self.assertIsNone(feed.publication_day("Sun, 02 Jan 2000 09:00:00"))
        self.assertIsNone(feed.publication_day("imprecise"))
        updated, = feed.parse_feed(RSS.replace(b"At least 10", b"Up to 10"))
        self.assertEqual(updated.reference, item.reference)
        self.assertNotEqual(updated.digest, item.digest)
        with self.assertRaisesRegex(feed.IngestionError, "invalid_feed"):
            feed.parse_feed(b"<!DOCTYPE rss><rss/>")
        with self.assertRaisesRegex(feed.IngestionError, "body_too_large"):
            feed.parse_feed(b" " * (feed.MAX_BYTES + 1))

    def test_redirect_and_content_approval_are_applied_to_every_fetch(self):
        url = "https://source.example/feed"
        redirect = (b"", {"http_code": 302, "redirect_url": "https://other.example/feed"}, {})
        success = (RSS, {"http_code": 200, "content_type": "application/rss+xml; charset=UTF-8"}, {})
        binary = (b"data", {"http_code": 200, "content_type": "application/octet-stream"}, {})
        with (patch.object(feed, "require_curl"), patch.object(feed, "resolve_public_host", return_value="8.8.8.8"),
              patch.object(feed, "request") as request):
            request.return_value = redirect
            with self.assertRaisesRegex(feed.IngestionError, "url_disallowed"):
                feed.fetch_feed(url, ["source.example"], ["application/rss+xml"], 4096)
            self.assertEqual(request.call_count, 1)
            request.side_effect = [redirect, success, binary]
            self.assertEqual(feed.fetch_feed(url, ["source.example", "other.example"], ["application/rss+xml"], 4096), RSS)
            with self.assertRaisesRegex(feed.IngestionError, "fetch_type_disallowed"):
                feed.fetch_feed(url, ["source.example"], ["application/rss+xml"], 4096)

    def test_nonpublic_dns_result_is_rejected_before_transport(self):
        addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with patch.object(feed.socket, "getaddrinfo", return_value=addresses):
            with self.assertRaisesRegex(feed.IngestionError, "network_disallowed"):
                feed.resolve_public_host("source.example", 1)


class IngestionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get("TEST_DATABASE_URL")
        if not cls.dsn:
            raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
        migrate(cls.dsn)

    def setUp(self):
        self.db = psycopg.connect(self.dsn, row_factory=dict_row)
        self.addCleanup(self.db.close)
        self.source_id = f"fixture-{uuid4()}"
        self.db.execute("""
            INSERT INTO evidence.policy_versions (version, rules, effective_on, reason)
            VALUES (%s, '{}', '2000-01-01', 'Synthetic ingestion test')
            """, (self.source_id,))
        self.db.execute("""
            INSERT INTO evidence.source_registry (
                source_id, organization, connector_type, policy_version, state, owner, allowed_content_types,
                max_bytes, retention_class, retention_days, approved_hosts, approved_by, reviewed_at,
                permission_reference, min_poll_interval_seconds, feed_url
            ) VALUES (%s, 'Fixture', 'fixture', %s, 'active', 'Test owner', ARRAY['text/plain','application/rss+xml'],
                4096, 'internal', 30, ARRAY['source.example'], 'Test owner', now(), 'Synthetic only', 60,
                'https://source.example/feed')
            """, (self.source_id, self.source_id))

    def jobs(self, kind):
        return self.db.execute("""
            SELECT * FROM evidence.jobs WHERE source_id = %s AND kind = %s ORDER BY job_id
            """, (self.source_id, kind)).fetchall()

    def test_reporting_window_gates_capture_and_withholds_changed_citations(self):
        scope = {
            "id": "additional-conflict-2025-q3", "language": "en", "enabled": True,
            "starts_on": "2025-07-01", "ends_on": "2025-09-30", "sources": [self.source_id],
            "regions": {"Reporting area": {"aliases": ["Fixture area"], "minimum_count": 5}},
            "approval_ref": "synthetic-test-approval",
        }

        def configure(approved):
            policy = f"{self.source_id}-{approved}"
            self.db.execute("""
                INSERT INTO evidence.policy_versions (version,rules,effective_on,reason,approved_by,approved_at)
                VALUES (%s,%s,'2000-01-01','Synthetic scope',%s,CASE WHEN %s THEN now() END)
                """, (policy, Jsonb({"reporting_window": scope}), "Test owner" if approved else None, approved))
            self.db.execute("""
                UPDATE evidence.source_registry SET connector_type='manual',policy_version=%s,
                    public_citation_allowed=true,permission_expires_at=now()+interval '1 day'
                WHERE source_id=%s
                """, (policy, self.source_id))
            return store.load_source(self.db, self.source_id)

        body = b"10 civilians were injured."
        draft = configure(False)
        with self.assertRaisesRegex(feed.IngestionError, "reporting_window_unapproved"):
            store.manual_import(self.db, draft, "draft", body, "en", date(2025, 7, 1))
        source = configure(True)
        for reference, language, published_on in (
            ("undated", "en", None), ("early", "en", date(2025, 6, 30)), ("non-english", "fr", date(2025, 7, 1)),
        ):
            with self.subTest(reference=reference):
                with self.assertRaisesRegex(feed.IngestionError, "reporting_window_outside_scope"):
                    store.manual_import(self.db, source, reference, body, language, published_on)
        version, reason = store.manual_import(self.db, source, "approved", body, "en", date(2025, 9, 30),
                                              citation="https://source.example/report")
        self.assertIsNone(reason)
        self.assertEqual([job["version_id"] for job in self.jobs("extract_version")], [version])
        stored = self.db.execute("SELECT canonical_reference FROM evidence.documents WHERE source_id=%s",
                                 (self.source_id,)).fetchall()
        self.assertEqual(stored, [{"canonical_reference": "approved"}])

        monitor.register(self.db, source, "approved")
        self.db.commit()
        with patch.object(monitor, "fetch_content", return_value=b"20 civilians were injured."):
            self.assertEqual(monitor.work_once(self.dsn), "changed")
        captured = self.db.execute("""
            SELECT v.version_id,d.citation_unavailable FROM evidence.document_versions v
            JOIN evidence.documents d USING(document_id) WHERE d.source_id=%s
            """, (self.source_id,)).fetchall()
        self.assertEqual(captured, [{"version_id": version, "citation_unavailable": True}])

    def test_manual_replay_change_quarantine_and_permission_loss(self):
        source = store.load_source(self.db, self.source_id)
        first = b"At least 10 civilians were injured."
        version, reason = store.manual_import(self.db, source, "SYN-D1", first, "en")
        self.assertIsNone(reason)
        self.assertEqual(store.manual_import(self.db, source, "SYN-D1", first, "en")[0], version)
        job, = self.jobs("extract_version")
        self.assertEqual(store.extraction_text(self.db, job["job_id"])["normalized_text"], first.decode())
        second, _ = store.manual_import(self.db, source, "SYN-D1", b"Up to 10 civilians were injured.", "en")
        self.assertNotEqual(second, version)
        self.assertEqual(self.jobs("review_document")[0]["reason"], "source_version_changed")
        with self.assertRaisesRegex(feed.IngestionError, "extraction_disallowed"):
            store.extraction_text(self.db, job["job_id"])

        for reference, body, language, expected in (
            ("SYN-unknown", b"Ambiguous language", "und", "unsupported_language"),
            ("SYN-unsafe", b"[SENSITIVE_LOCATION_TEST_MARKER]", "en", "unsafe_text"),
            ("SYN-binary", b"\xff\x00", "en", "unsupported_text"),
        ):
            blocked, reason = store.manual_import(self.db, source, reference, body, language)
            self.assertEqual(reason, expected)
            self.assertIsNone(self.db.execute("SELECT 1 FROM evidence.document_version_content WHERE version_id = %s",
                                              (blocked,)).fetchone())
        self.assertEqual(len(self.jobs("extract_version")), 2)
        store.mark_citation_unavailable(self.db, source, "SYN-D1")
        other_job = self.jobs("extract_version")[1]
        with self.assertRaisesRegex(feed.IngestionError, "extraction_disallowed"):
            store.extraction_text(self.db, other_job["job_id"])
        self.db.execute("UPDATE evidence.source_registry SET state = 'paused', pause_reason = 'permission_revoked' WHERE source_id = %s",
                        (self.source_id,))
        self.assertEqual(self.jobs("review_source")[0]["reason"], "source_policy_changed")
        self.assertTrue(all(entry["state"] == "dead" for entry in self.jobs("extract_version")))
        with self.assertRaisesRegex(feed.IngestionError, "source_inactive"):
            store.manual_import(self.db, store.load_source(self.db, self.source_id), "SYN-D1", first, "en")

    def test_rss_requires_exact_review_and_retention_purge_keeps_version(self):
        source = store.load_source(self.db, self.source_id)
        item, = feed.parse_feed(RSS)
        store.record_feed_items(self.db, source, [item, item])
        self.assertEqual(self.jobs("extract_version"), [])
        job, = self.jobs("screen_version")
        version_id = job["version_id"]
        with self.assertRaisesRegex(feed.IngestionError, "review_text_mismatch"):
            store.approve_text(self.db, source, version_id, b"Different text", "en")
        store.approve_text(self.db, source, version_id, item.body, "en")
        extract, = self.jobs("extract_version")
        self.assertEqual(store.extraction_text(self.db, extract["job_id"])["normalized_text"], item.body.decode())
        self.db.execute("UPDATE evidence.ingestion_observations SET screened_at = now() - interval '31 days' WHERE version_id = %s",
                        (version_id,))
        self.assertEqual(store.purge_expired(self.db, source), 1)
        with self.assertRaisesRegex(feed.IngestionError, "retention_expired"):
            store.approve_text(self.db, source, version_id, item.body, "en")
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM evidence.document_versions WHERE version_id = %s",
                                             (version_id,)).fetchone())

    def test_purge_preserves_unmanaged_content(self):
        source = store.load_source(self.db, self.source_id)
        item, = feed.parse_feed(RSS)
        version_id, _, _ = store.capture(self.db, source, item)
        self.db.execute("INSERT INTO evidence.document_version_content (version_id, snapshot_reference) VALUES (%s, %s)",
                        (version_id, "fixture:legacy-snapshot"))
        self.assertEqual(store.purge_expired(self.db, source), 0)

    def test_worker_reclaims_lease_and_replays_without_duplicate_capture(self):
        self.db.execute("UPDATE evidence.source_registry SET connector_type = 'rss' WHERE source_id = %s", (self.source_id,))
        self.assertEqual(queue.schedule(self.db), 1)
        abandoned = queue.claim_poll(self.db)
        self.assertEqual(queue.schedule(self.db), 0)
        self.db.execute("UPDATE evidence.jobs SET lease_until = now() - interval '1 second' WHERE job_id = %s",
                        (abandoned["job_id"],))
        self.db.commit()

        with patch.object(queue, "fetch_feed", side_effect=feed.IngestionError("network_failure", retryable=True)):
            self.assertEqual(queue.work_once(self.dsn), "retry")
        after_retry, = self.jobs("poll_source")
        self.assertEqual((after_retry["attempt_count"], after_retry["state"]), (2, "pending"))
        self.assertGreater(after_retry["next_attempt_at"], abandoned["next_attempt_at"])
        with self.assertRaisesRegex(feed.IngestionError, "lease_lost"):
            queue.lock_lease(self.db, abandoned)
        self.assertIsNone(queue.claim_poll(self.db))
        self.db.execute("UPDATE evidence.jobs SET next_attempt_at = now() WHERE job_id = %s", (abandoned["job_id"],))
        self.db.execute("UPDATE evidence.source_registry SET next_poll_at = now() WHERE source_id = %s", (self.source_id,))
        self.db.commit()

        with patch.object(queue, "fetch_feed", side_effect=feed.IngestionError("source_unavailable")):
            self.assertEqual(queue.work_once(self.dsn), "dead")
        self.assertEqual(self.jobs("review_source")[0]["reason"], "source_unavailable")
        self.assertTrue(queue.replay(self.db, abandoned["job_id"]))
        self.db.execute("UPDATE evidence.source_registry SET next_poll_at = now() WHERE source_id = %s", (self.source_id,))
        self.db.commit()
        with patch.object(queue, "fetch_feed", return_value=RSS):
            self.assertEqual(queue.work_once(self.dsn), "done")
        self.assertEqual(self.db.execute("""
            SELECT success FROM evidence.fetch_attempts WHERE job_id=%s ORDER BY completed_at
            """, (abandoned["job_id"],)).fetchall(),
            [{"success": False}, {"success": False}, {"success": True}])
        self.assertEqual(len(self.jobs("screen_version")), 1)
        self.assertEqual(self.jobs("extract_version"), [])
        self.assertEqual(queue.schedule(self.db), 0)
        self.db.execute("UPDATE evidence.source_registry SET state = 'disabled' WHERE source_id = %s", (self.source_id,))
        self.db.commit()

    def test_policy_change_during_fetch_discards_the_response(self):
        self.db.execute("UPDATE evidence.source_registry SET connector_type = 'rss' WHERE source_id = %s", (self.source_id,))
        self.assertEqual(queue.schedule(self.db), 1)
        self.db.commit()

        def pause_during_fetch(*_):
            self.db.execute("""
                UPDATE evidence.source_registry SET state = 'paused', pause_reason = 'permission_revoked'
                WHERE source_id = %s
                """, (self.source_id,))
            self.db.commit()
            return RSS

        with patch.object(queue, "fetch_feed", side_effect=pause_during_fetch):
            self.assertEqual(queue.work_once(self.dsn), "dead")
        self.assertEqual(self.jobs("poll_source")[0]["last_error"], "source_policy_changed")
        self.assertEqual(self.jobs("screen_version"), [])
        self.assertIsNone(self.db.execute("SELECT 1 FROM evidence.documents WHERE source_id = %s",
                                         (self.source_id,)).fetchone())

    def test_monitor_permission_expiry_and_inflight_change_fail_closed(self):
        policy = self.source_id + "-approved"
        self.db.execute("""
            INSERT INTO evidence.policy_versions(version,rules,effective_on,reason,approved_by,approved_at)
            VALUES (%s,'{}',current_date,'Synthetic approval','Test owner',now())
            """, (policy,))
        self.db.execute("""
            UPDATE evidence.source_registry SET connector_type='manual',policy_version=%s,
                public_citation_allowed=true,permission_expires_at=now()+interval '1 day'
            WHERE source_id=%s
            """, (policy, self.source_id))
        source = store.load_source(self.db, self.source_id)
        original = b"10 civilians were injured."
        version, reason = store.manual_import(self.db, source, "MON-1", original, "en",
                                              citation="https://source.example/report")
        self.assertIsNone(reason)
        monitor.register(self.db, source, "MON-1")
        self.db.commit()

        def expire_during_fetch(*_):
            self.db.execute("UPDATE evidence.source_registry SET permission_expires_at=now()-interval '1 second' WHERE source_id=%s",
                            (self.source_id,))
            self.db.commit()
            return b"20 civilians were injured."

        with patch.object(monitor, "fetch_content", side_effect=expire_during_fetch):
            self.assertEqual(monitor.work_once(self.dsn), "stale")
        self.assertEqual(self.db.execute("SELECT latest_version_id FROM evidence.documents WHERE source_id=%s",
                                         (self.source_id,)).fetchone()["latest_version_id"], version)
        self.db.commit()
        with patch.object(monitor, "fetch_content") as fetch:
            self.assertEqual(monitor.work_once(self.dsn), "idle")
            fetch.assert_not_called()
        source = store.load_source(self.db, self.source_id)
        self.assertEqual((source["state"], source["pause_reason"]), ("paused", "permission_expired"))
        with self.assertRaisesRegex(feed.IngestionError, "source_inactive"):
            monitor.register(self.db, source, "MON-1")
        self.db.commit()
