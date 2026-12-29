import json
import shutil
import tempfile
import unittest
from pathlib import Path

from backend.evaluation.evaluate import load_split
from backend.evaluation.reporting_window import WINDOW_CORPUS, evaluate_window


class ReportingWindowEvaluationTest(unittest.TestCase):
    def setUp(self):
        self.corpus = Path(self.enterContext(tempfile.TemporaryDirectory())) / "window"
        shutil.copytree(WINDOW_CORPUS, self.corpus)

    def test_reassesses_coverage_and_disclosure_without_approval(self):
        report = evaluate_window(self.corpus)

        self.assertEqual(report["disposition"], "held_pending_separate_approval")
        self.assertFalse(report["scope"]["enabled"])
        self.assertTrue(report["coverage_discontinuity"])
        for comparison in report["coverage"].values():
            self.assertTrue(comparison["mix_changed"])
            self.assertEqual(comparison["reporting_window_documents"], 11)
            self.assertEqual(sum(category["previous_held_out"] for category in comparison["categories"].values()),
                             comparison["previous_held_out_documents"])
        independence = report["source_independence"]
        self.assertEqual(independence["documents"], 11)
        self.assertEqual(independence["distinct_declared_origins"], 3)
        self.assertEqual(independence["origins_shared_across_sources"], 1)
        disclosure = report["simulated_disclosure"]
        self.assertEqual(disclosure["documents"]["h81"][0]["public_region"], "Silverbank Region")
        self.assertEqual(disclosure["outcomes"], {
            "coarse_region_candidate": 4,
            "reporting_window_geography_held": 1,
            "reporting_window_count_held": 3,
            "reporting_window_dates_held": 1,
        })
        self.assertEqual(disclosure["held_counts_by_value_kind"], {"approximate": 1, "exact": 1, "lower_bound": 1})
        self.assertEqual(disclosure["documents_without_gold_claims"], 2)
        self.assertEqual(report["extraction"]["disposition"], "manual_review_only")

    def test_validates_document_source_and_publication_scope(self):
        path = self.corpus / "scope.json"
        scope = json.loads(path.read_text())
        for invalid, error in (
            (scope | {"sources": [*scope["sources"], "absent-source"]}, "exactly the configured sources"),
            (scope | {"documents": {}}, "exactly the corpus documents"),
            (scope | {"documents": scope["documents"] | {
                "h80": scope["documents"]["h80"] | {"published_on": "2025-06-30"},
            }}, "Out-of-scope document metadata for h80"),
        ):
            with self.subTest(error=error):
                path.write_text(json.dumps(invalid))
                with self.assertRaisesRegex(ValueError, error):
                    evaluate_window(self.corpus)

    def test_holds_exact_duplicates_declared_as_different_origins(self):
        docs, _ = load_split("held_out", self.corpus)
        docs[2] = docs[0] | {"id": docs[2]["id"]}
        self.write_documents(docs)

        with self.assertRaisesRegex(ValueError, "Exact repeated text has conflicting origin IDs"):
            evaluate_window(self.corpus)

    def test_rejects_reuse_from_either_prior_split(self):
        docs, _ = load_split("held_out", self.corpus)
        for split in ("development", "held_out"):
            with self.subTest(split=split):
                earlier, _ = load_split(split)
                first = earlier[0] | {"id": docs[0]["id"], "family": docs[0]["family"]}
                self.write_documents([first, *docs[1:]])
                with self.assertRaisesRegex(ValueError, f"previous {split} share text"):
                    evaluate_window(self.corpus)

    def write_documents(self, documents):
        (self.corpus / "held_out.jsonl").write_text("".join(f"{json.dumps(doc)}\n" for doc in documents))
