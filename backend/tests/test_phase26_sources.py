"""Phase 2.6 tests: gzip/BOM RSS compatibility, GDELT rate/circuit/discovery guards, and HDX CKAN."""

import gzip
import json
import unittest
from datetime import date
from unittest.mock import patch

from backend.ingestion import feed, gdelt, hdx, store


SAMPLE_UN_RSS = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<rss version="2.0"><channel><language>en</language>'
    b'<item><guid>https://news.un.org/en/story/2026/12/1169084</guid>'
    b'<title>UN Update</title>'
    b'<pubDate>Tue, 29 Dec 2026 12:00:00 +0000</pubDate>'
    b'<description>On 2026-12-29, 8 civilians were injured.</description></item>'
    b'</channel></rss>'
)


class FeedCompatibilityTests(unittest.TestCase):
    def test_gzip_feed_supported_and_bomb_blocked(self):
        gz = gzip.compress(SAMPLE_UN_RSS)
        with (
            patch.object(feed, "require_curl"),
            patch.object(feed, "resolve_public_host", return_value="8.8.8.8"),
            patch.object(feed, "request", return_value=(
                gz,
                {"http_code": 200, "content_type": "application/rss+xml; charset=utf-8"},
                {"content-encoding": ["gzip"]},
            )),
        ):
            body = feed.fetch_feed(
                "https://news.un.org/feed/subscribe/en/news/topic/peace-and-security/feed/rss.xml",
                ["news.un.org"],
                ["application/rss+xml"],
                feed.MAX_BYTES,
            )
            items = feed.parse_feed(body)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].published_on, date(2026, 12, 29))

        # Gzip bomb exceeding limit must be rejected cleanly.
        bomb = gzip.compress(b"A" * 2048)
        with self.assertRaisesRegex(feed.IngestionError, "body_too_large"):
            feed._gunzip_bounded(bomb, 512)

    def test_utf8_bom_who_date_and_icrc_conservative_date(self):
        bom_rss = b"\xef\xbb\xbf" + SAMPLE_UN_RSS.replace(
            b"Tue, 29 Dec 2026 12:00:00 +0000", b"Sat, 10 Oct 2026 07:49:45 Z"
        )
        items = feed.parse_feed(bom_rss)
        self.assertEqual(items[0].published_on, date(2026, 10, 10))

        # Non-RFC-2822 ICRC format has no timezone -> stay conservatively None.
        self.assertIsNone(feed.publication_day("Thursday, December 17, 2026 - 08:00"))

    def test_cross_feed_un_news_syndication_uses_same_reference(self):
        a = feed.parse_feed(SAMPLE_UN_RSS)[0]
        b = feed.parse_feed(SAMPLE_UN_RSS.replace(b"UN Update", b"UN Update Crosspost"))[0]
        self.assertEqual(a.reference, b.reference)


class GDELTConnectorTests(unittest.TestCase):
    def test_rate_limit_detection_on_429_503_and_http_200_plaintext(self):
        msg = b"Please limit requests to one every 5 seconds or contact kalev.leetaru5@gmail.com"
        self.assertTrue(gdelt.is_rate_limited(429, "", msg))
        self.assertTrue(gdelt.is_rate_limited(503, "text/plain", b"Service Unavailable"))
        # Plain-text rate-limit response disguised as HTTP 200 MUST be caught.
        self.assertTrue(gdelt.is_rate_limited(200, "text/html", msg))
        self.assertTrue(gdelt.is_rate_limited(200, "text/plain", b"Notice: slow down"))
        self.assertFalse(gdelt.is_rate_limited(200, "application/json; charset=utf-8", b'{"articles":[]}'))

    def test_retry_after_and_backoff_bounds(self):
        self.assertEqual(gdelt.parse_retry_after("3"), gdelt.MIN_INTERVAL_SECONDS)
        self.assertEqual(gdelt.parse_retry_after("45"), 45)
        self.assertEqual(gdelt.parse_retry_after("99999"), 3600)
        self.assertIsNone(gdelt.parse_retry_after("nonsense"))
        delay = gdelt.backoff_seconds(2)
        self.assertGreaterEqual(delay, 41)
        self.assertLessEqual(delay, 50)

    def test_parse_allowlist_dedup_and_invalid_json_rejection(self):
        payload = json.dumps({
            "articles": [
                {"url": "https://news.un.org/en/story/1", "title": "A", "seendate": "20261229T120000Z", "language": "English"},
                {"url": "https://news.un.org/en/story/1", "title": "Dup", "seendate": "20261229T120000Z", "language": "English"},
                {"url": "https://unapproved.example/a", "title": "B"},
                {"url": "http://insecure.example/c", "title": "C"},
            ]
        }).encode("utf-8")
        _, items = gdelt.parse_articles(payload, "application/json", frozenset({"news.un.org"}))
        self.assertEqual(len(items), 2)
        by_domain = {i.domain: i for i in items}
        self.assertTrue(by_domain["news.un.org"].permitted_for_fetch)
        self.assertFalse(by_domain["unapproved.example"].permitted_for_fetch)

        with self.assertRaisesRegex(feed.IngestionError, "gdelt_rate_limited"):
            gdelt.parse_articles(b"Please limit requests to one every 5 seconds", "text/plain", frozenset())
        with self.assertRaisesRegex(feed.IngestionError, "fetch_type_disallowed"):
            gdelt.parse_articles(b"", "text/html", frozenset())
        with self.assertRaisesRegex(feed.IngestionError, "gdelt_invalid_json"):
            gdelt.parse_articles(b"{not-json", "application/json", frozenset())

    def test_query_hash_is_canonical(self):
        h1 = gdelt.query_hash("humanitarian", "24h", 10, ["b.org", "a.org"])
        h2 = gdelt.query_hash(" humanitarian ", "24H", 10, ["a.org", "b.org"])
        self.assertEqual(h1, h2)


class HDXConnectorTests(unittest.TestCase):
    def test_package_search_license_validation_and_download_guards(self):
        raw = json.dumps({
            "success": True,
            "result": {
                "results": [
                    {
                        "id": "ds-1",
                        "name": "ukraine-civilians",
                        "title": "Ukraine Civilian Casualties",
                        "organization": {"title": "OCHA Ukraine"},
                        "license_id": "cc-by-igo",
                        "license_title": "CC BY IGO",
                        "metadata_modified": "2026-12-01T00:00:00Z",
                        "resources": [
                            {"id": "r1", "name": "summary.csv", "format": "CSV", "download_url": "https://data.humdata.org/file.csv", "broken_link": False},
                            {"id": "r2", "name": "broken.csv", "format": "CSV", "download_url": "https://docs.google.com/sheet.csv", "broken_link": True},
                        ],
                    },
                    {
                        "id": "ds-2",
                        "name": "acled-restricted",
                        "title": "ACLED Conflict Data",
                        "organization": {"title": "ACLED"},
                        "license_id": "hdx-other",
                        "resources": [
                            {"id": "r3", "name": "events.csv", "format": "CSV", "download_url": "https://data.humdata.org/events.csv"},
                        ],
                    },
                ]
            },
        }).encode("utf-8")
        datasets = hdx.parse_package_search(raw, "conflict")
        self.assertEqual(len(datasets), 2)
        self.assertTrue(datasets[0].license_approved)
        self.assertFalse(datasets[1].license_approved)
        self.assertIn("conflict", hdx.DEFAULT_HDX_QUERIES)
        self.assertIn("civilian protection", hdx.DEFAULT_HDX_QUERIES)
        self.assertIn("humanitarian needs", hdx.DEFAULT_HDX_QUERIES)
        self.assertIn("food insecurity", hdx.DEFAULT_HDX_QUERIES)
        self.assertIn("refugees", hdx.DEFAULT_HDX_QUERIES)

        with self.assertRaisesRegex(feed.IngestionError, "license_disallowed"):
            hdx.download_resource(datasets[1], datasets[1].resources[0], approved_hosts={"data.humdata.org"}, content_type="text/csv")
        with self.assertRaisesRegex(feed.IngestionError, "source_unavailable"):
            hdx.download_resource(datasets[0], datasets[0].resources[1], approved_hosts={"data.humdata.org", "docs.google.com"}, content_type="text/csv")
        with self.assertRaisesRegex(feed.IngestionError, "url_disallowed"):
            hdx.download_resource(datasets[0], datasets[0].resources[0], approved_hosts={"other.example"}, content_type="text/csv")
        with self.assertRaisesRegex(feed.IngestionError, "unsupported_document_type"):
            hdx.download_resource(datasets[0], datasets[0].resources[0], approved_hosts={"data.humdata.org"}, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


if __name__ == "__main__":
    unittest.main()
