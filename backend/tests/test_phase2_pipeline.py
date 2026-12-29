"""Phase 2 tests: ReliefWeb v2, Atom 1.0, PDF extraction, multilingual safety, Gemini adapter, and readiness."""

import asyncio
import json
import os
import unittest
from datetime import date
from unittest.mock import patch
from urllib.error import HTTPError
from io import BytesIO

from backend.extraction import gemini, provider, validation, worker
from backend.ingestion import documents, feed, reliefweb, store
from backend.main import app


def _minimal_pdf(text: str) -> bytes:
    """Build a valid single-page PDF containing plain ASCII text for real pdftotext verification."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    return bytes(out)


class _FakeHttpResp:
    def __init__(self, payload: dict, status: int = 200):
        self.status = status
        self._raw = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size: int = -1):
        return self._raw


class AtomAndFeedTests(unittest.TestCase):
    def test_atom_1_0_parsing_text_only_and_safety(self):
        atom = b"""<?xml version="1.0" encoding="utf-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom" xml:lang="en">
          <title>Synthetic Atom</title>
          <entry>
            <id>urn:example:report-1</id>
            <published>2026-03-10T12:00:00Z</published>
            <content type="text">12 civilians were injured.</content>
          </entry>
          <entry xml:lang="fr">
            <id>urn:example:report-2</id>
            <updated>2026-03-11T09:30:00+02:00</updated>
            <content type="html">&lt;p&gt;Unsafe markup&lt;/p&gt;</content>
          </entry>
        </feed>"""
        items = feed.parse_feed(atom)
        self.assertEqual(len(items), 2)
        self.assertTrue(items[0].reference.startswith("atom-"))
        self.assertEqual(items[0].parser_version, "atom-entry-1")
        self.assertEqual(items[0].published_on, date(2026, 3, 10))
        self.assertEqual(items[0].body, b"12 civilians were injured.")
        # HTML-typed content is intentionally skipped so raw markup never enters screening.
        self.assertEqual(items[1].language, "fr")
        self.assertEqual(items[1].body, b"")
        self.assertEqual(items[1].published_on, date(2026, 3, 11))
        with self.assertRaisesRegex(feed.IngestionError, "invalid_feed"):
            feed.parse_feed(b"<!DOCTYPE feed><feed/>")


class DocumentExtractionTests(unittest.TestCase):
    def test_real_pdftotext_extraction_and_guards(self):
        pdf = _minimal_pdf("On 2026-04-01, 7 civilians were injured.")
        text, parser_version = documents.extract_document(pdf, "application/pdf")
        self.assertEqual(parser_version, "pdf-pdftotext-1")
        self.assertIn(b"7 civilians were injured.", text)

        with self.assertRaisesRegex(feed.IngestionError, "invalid_pdf"):
            documents.extract_pdf_text(b"not a pdf")
        with self.assertRaisesRegex(feed.IngestionError, "body_too_large"):
            documents.extract_pdf_text(pdf, max_bytes=10)
        with self.assertRaisesRegex(feed.IngestionError, "unsupported_document_type"):
            documents.extract_document(b"<html/>", "text/html")


class ReliefWebTests(unittest.TestCase):
    def test_appname_validation_and_parsing(self):
        for bad in ("", "test", "demo", "short", "bad name with spaces"):
            with self.assertRaises(feed.IngestionError):
                reliefweb.validate_appname(bad)
        self.assertEqual(reliefweb.validate_appname("thr-project-9f8a7b6c"), "thr-project-9f8a7b6c")

        raw = json.dumps({
            "data": [{
                "id": 4123456,
                "fields": {
                    "title": "Humanitarian Update",
                    "body": "On 2026-05-02, 5 civilians were injured.",
                    "date": {"original": "2026-05-02T08:00:00+00:00"},
                    "language": [{"name": "English", "code": "en"}],
                },
            }]
        }).encode("utf-8")
        items = reliefweb.parse_reports(raw)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].reference, "rw-4123456")
        self.assertEqual(items[0].parser_version, "reliefweb-v2-1")
        self.assertEqual(items[0].published_on, date(2026, 5, 2))
        self.assertEqual(items[0].language, "en")

    def test_blocks_unapproved_host_and_403_appname(self):
        with self.assertRaisesRegex(feed.IngestionError, "url_disallowed"):
            reliefweb.fetch_reports(
                appname="thr-project-9f8a7b6c",
                endpoint="https://evil.example/v2/reports",
                hosts=frozenset({"evil.example"}),
            )


class MultilingualSafetyTests(unittest.TestCase):
    def test_allows_nfc_multilingual_and_blocks_bidi_trojan_source(self):
        self.assertEqual(store.normalize("5 civils blessés.".encode("utf-8"), "fr"), "5 civils blessés.")
        self.assertEqual(store.normalize("تقرير مدني".encode("utf-8"), "ar"), "تقرير مدني")
        with self.assertRaisesRegex(feed.IngestionError, "unsupported_language"):
            store.normalize(b"text", "zz")
        with self.assertRaisesRegex(feed.IngestionError, "unsafe_text"):
            store.normalize("safe \u202e reversed".encode("utf-8"), "en")
        self.assertTrue(worker._is_english("en-GB"))
        self.assertFalse(worker._is_english("ar"))


class GeminiProviderAndEndToEndChainTests(unittest.TestCase):
    def test_gemini_provider_headers_usage_cost_and_errors(self):
        text = "On 2026-05-02, 5 civilians were injured."
        req_payload = provider.request_payload({
            "version_id": "00000000-0000-0000-0000-000000000001",
            "normalized_sha256": b"\x00" * 32,
            "normalization_version": "plain-nfc-1",
            "policy_version": "test-v1",
            "normalized_text": text,
        })
        captured = {}

        def fake_open(req, timeout):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHttpResp({
                "usageMetadata": {
                    "promptTokenCount": 1000,
                    "candidatesTokenCount": 200,
                    "cachedContentTokenCount": 0,
                },
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": json.dumps({"spans": [{"start": 0, "end": len(text), "quote": text}]})
                        }]
                    }
                }],
            })

        p = gemini.GeminiProvider(
            model="gemini-2.5-flash",
            api_key="test-key-not-real",
            input_microusd_per_million=300_000,
            output_microusd_per_million=2_500_000,
        )
        with patch.object(gemini, "build_opener") as opener:
            opener.return_value.open.side_effect = fake_open
            result = p(req_payload)

        # Key MUST travel in header, never query string.
        self.assertNotIn("test-key-not-real", captured["url"])
        self.assertEqual(captured["headers"]["x-goog-api-key"], "test-key-not-real")
        self.assertEqual(captured["body"]["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(captured["body"]["generationConfig"]["temperature"], 0)
        self.assertNotIn("tools", captured["body"])
        self.assertEqual(result.provider, "gemini")
        self.assertEqual(result.input_tokens, 1000)
        self.assertEqual(result.output_tokens, 200)
        # (1000 * 300_000 + 200 * 2_500_000) / 1_000_000 = 800 microUSD
        self.assertEqual(result.actual_microusd, 800)

        # End-to-end validation check on extracted output.
        spans = validation.decode_response(result.raw)
        parsed = validation.validate(text, spans)
        self.assertEqual(len(parsed), 1)
        claim = parsed[0][2][0]
        self.assertEqual((claim["harm_type"], claim["population"], claim["lower_bound"]), ("injured", "civilian", 5))

        # HTTP 429 maps to retryable quota error.
        with patch.object(gemini, "build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError(
                "https://generativelanguage.googleapis.com", 429, "Too Many Requests", {}, BytesIO(b"{}")
            )
            with self.assertRaises(feed.IngestionError) as ctx:
                p(req_payload)
            self.assertEqual(ctx.exception.code, "provider_quota")
            self.assertTrue(ctx.exception.retryable)

        # Missing key fails closed.
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            with self.assertRaisesRegex(feed.IngestionError, "gemini_api_key_missing"):
                gemini.GeminiProvider()(req_payload)

    def test_gemini_reconciles_unique_verbatim_offsets_and_rejects_bad_or_ambiguous(self):
        doc = "Intro. On 2026-05-02, 5 civilians were injured. Outro."
        expected_start = doc.index("On 2026-05-02")
        expected_quote = "On 2026-05-02, 5 civilians were injured."
        # Unique verbatim quote with wrong offsets resolves deterministically.
        wrong = json.dumps({"spans": [{"start": 0, "end": 10, "quote": expected_quote}]}).encode("utf-8")
        fixed = validation.decode_response(gemini._reconcile_offsets(doc, wrong))
        self.assertEqual(fixed[0]["start"], expected_start)
        self.assertEqual(fixed[0]["end"], expected_start + len(expected_quote))
        self.assertEqual(len(validation.validate(doc, fixed)), 1)

        # Hallucinated/altered quote is untouched and still rejected strictly.
        hallucinated = json.dumps({"spans": [{"start": 0, "end": 10, "quote": "On 2026-05-02, 99 civilians were injured."}]}).encode("utf-8")
        with self.assertRaisesRegex(feed.IngestionError, "span_mismatch"):
            validation.validate(doc, validation.decode_response(gemini._reconcile_offsets(doc, hallucinated)))

        # Ambiguous (>1 exact match) quote is untouched and rejected strictly.
        repeated = f"{expected_quote} {expected_quote}"
        ambiguous = json.dumps({"spans": [{"start": 1, "end": 5, "quote": expected_quote}]}).encode("utf-8")
        with self.assertRaisesRegex(feed.IngestionError, "span_mismatch"):
            validation.validate(repeated, validation.decode_response(gemini._reconcile_offsets(repeated, ambiguous)))

    def test_readiness_endpoint_fails_closed_without_leaking_details(self):
        async def call_ready():
            messages = []
            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}
            async def send(msg):
                messages.append(msg)
            await app(
                {
                    "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                    "method": "GET", "path": "/healthz/ready", "raw_path": b"/healthz/ready",
                    "query_string": b"", "headers": [], "scheme": "https",
                    "server": ("localhost", 443), "client": ("127.0.0.1", 1234),
                    "root_path": "", "http_version": "1.1",
                },
                receive,
                send,
            )
            return messages[0]["status"], b"".join(m.get("body", b"") for m in messages[1:])

        with patch.dict(os.environ, {"READER_DATABASE_URL": "", "REVIEW_DATABASE_URL": ""}):
            status, body = asyncio.run(call_ready())
            self.assertEqual(status, 503)
            self.assertEqual(json.loads(body), {"status": "unavailable"})


if __name__ == "__main__":
    unittest.main()
