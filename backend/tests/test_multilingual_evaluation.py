import json
import unittest
from hashlib import sha256

from backend.evaluation.multilingual import CORPUS, DIMENSIONS, evaluate, load_cases, span_valid


class MultilingualEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contents = CORPUS.read_bytes()

    def test_default_report_discloses_fixture_coverage_and_holds(self):
        report = evaluate(self.contents)
        self.assertEqual(report["disposition"], "held_pending_qualified_review")
        self.assertEqual(report["coverage"]["language_counts"], {"de": 1, "es": 4, "fr": 4})
        languages = report["by_language"]
        self.assertEqual(languages["de"]["expected_holds"], {"unsupported_language": 1})
        self.assertEqual(languages["es"]["expected_holds"]["invalid_span"], 1)
        self.assertEqual(languages["fr"]["expected_holds"]["source_extraction_failed"], 1)
        self.assertIsNone(languages["es"]["accuracy"]["meaning"]["rate"])

    def test_replay_exposes_missed_qualifiers_and_false_independence(self):
        gold = {case["id"]: case["gold"] for case in load_cases(self.contents)}
        accepted = {"decision": "approve", "hold_reason": None, **dict.fromkeys(DIMENSIONS, "pass")}
        capture = {"corpus_sha256": sha256(self.contents).hexdigest(), "reviews": gold | {
            "es-qualified-estimate": accepted,
            "es-repeated-origin": accepted,
            "fr-place-uncertain": accepted,
        }}
        languages = evaluate(self.contents, capture)["by_language"]
        self.assertEqual(languages["es"]["unsafe_approvals"], 2)
        self.assertEqual(languages["fr"]["unsafe_approvals"], 1)
        for field in ("meaning", "qualifiers", "source_dependence"):
            self.assertEqual(languages["es"]["accuracy"][field]["numerator"], 2)
            self.assertEqual(languages["es"]["accuracy"][field]["denominator"], 3)
        self.assertEqual(languages["fr"]["accuracy"]["transliteration"]["numerator"], 2)
        self.assertEqual(languages["fr"]["accuracy"]["comparability"]["numerator"], 2)
        with self.assertRaisesRegex(ValueError, "another corpus revision"):
            evaluate(self.contents + b"\n", capture)

    def test_span_is_exact_nfc_and_cannot_reuse_the_original_version(self):
        span = {"version": "document-v1", "text": "Aé B", "start": 1, "end": 2, "quote": "é"}
        self.assertTrue(span_valid(span))
        self.assertFalse(span_valid(span | {"text": "Ae\u0301 B", "end": 3, "quote": "e\u0301"}))
        self.assertFalse(span_valid(span | {"end": 3}))
        cases = json.loads(self.contents)
        cases[0]["translated"]["version"] = cases[0]["original"]["version"]
        with self.assertRaisesRegex(ValueError, "span or capture failure"):
            load_cases(json.dumps(cases).encode())

    def test_distribution_uses_language_share_and_flags_a_new_language(self):
        same = {"coverage": {"language_counts": {"es": 8, "fr": 8, "de": 2}}}
        self.assertFalse(evaluate(self.contents, baseline=same)["coverage"]["coverage_changed"])
        before = {"coverage": {"language_counts": {"en": 10, "es": 10}}}
        coverage = evaluate(self.contents, baseline=before)["coverage"]
        self.assertTrue(coverage["coverage_changed"])
        self.assertEqual(coverage["shares"]["en"], {"current": 0.0, "previous": 0.5})
        self.assertEqual(coverage["shares"]["de"], {"current": 0.111111, "previous": 0.0})
