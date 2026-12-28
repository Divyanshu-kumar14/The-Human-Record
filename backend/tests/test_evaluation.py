import copy
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from backend.evaluation import baseline
from backend.evaluation.evaluate import (
    CORPUS, NORMALIZATION_VERSION, POLICY_VERSION, evaluate, evaluate_document,
    load_corpus, load_responses, rate,
)
from backend.extraction import provider


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus()
        cls.documents = {
            doc["id"]: doc for documents, _ in cls.corpus.values() for doc in documents
        }

    def test_baseline_regression_on_both_frozen_splits(self):
        for split, counts in (("development", (36, 42, 5, 12)), ("held_out", (31, 42, 7, 15))):
            with self.subTest(split=split):
                documents, digest = self.corpus[split]
                self.assertEqual(len(documents), 50)
                report = evaluate(split, documents, digest)
                hits, eligible_gold, abstained, held = counts
                summary = report["summary"]
                self.assertEqual(summary["precision"], rate(hits, hits))
                self.assertEqual(summary["recall"], rate(hits, eligible_gold))
                self.assertEqual(summary["abstention"], rate(abstained, 50))
                self.assertEqual(summary["held_documents"], held)
                self.assertEqual(summary["processing_errors"], 0)
                self.assertEqual(report["disposition"], "manual_review_only")
                self.assertEqual(
                    report["point_target_comparison"],
                    "manual_review_only" if split == "held_out" else "meets_point_targets_editorial_review_required",
                )
                for row in report["documents"]:
                    self.assertEqual(row["reason"], row["expected_baseline_hold"], row["id"])

    def test_wrong_meaning_on_correct_span_is_a_miss_and_an_extra(self):
        fixture = copy.deepcopy(self.documents["h17"])
        fixture["gold"][0]["claim"].update(value_kind="not_reported", lower_bound=None,
                                            upper_bound=None, original_expression=None,
                                            qualifier="not_reported")
        row = evaluate_document(fixture, baseline.select(fixture["text"]))
        self.assertEqual((row["faithful"], row["unsupported_drafts"]), (0, 1))
        self.assertEqual(row["misses"][0]["reason"], "meaning_mismatch")

    def test_invalid_provider_response_is_an_error_and_keeps_gold_in_recall(self):
        row = evaluate_document(self.documents["h12"], b'{"spans":"malformed"}')
        self.assertEqual((row["status"], row["reason"]), ("error", "provider_invalid_output"))
        self.assertEqual((row["gold"], row["drafts"]), (1, 0))
        self.assertEqual(len(row["misses"]), 1)
        self.assertEqual(rate(0, 0)["wilson_95"], None)

    def test_capture_binds_raw_provider_outputs_to_the_exact_split(self):
        document = self.documents["h12"]
        capture = {
            "corpus_sha256": "fixture-digest", "prompt_version": provider.PROMPT_VERSION,
            "schema_version": provider.SCHEMA_VERSION,
            "normalization_version": NORMALIZATION_VERSION, "policy_version": POLICY_VERSION,
            "extractor_version": "recorded-flavor-1",
            "responses": {document["id"]: "{}"},
        }
        with TemporaryDirectory() as directory:
            path = Path(directory) / "capture.json"
            path.write_text(json.dumps(capture))
            responses, version, _ = load_responses(path, [document], "fixture-digest")
            self.assertEqual((responses, version), ({document["id"]: b"{}"}, "recorded-flavor-1"))
            with self.assertRaisesRegex(ValueError, "does not match"):
                load_responses(path, [document], "another-split")
            with self.assertRaisesRegex(ValueError, "one raw response"):
                load_responses(path, [document, self.documents["h13"]], "fixture-digest")

    def test_downstream_fixtures_use_existing_same_split_documents(self):
        seen_pairs = set()
        for pair in json.loads((CORPUS / "lineage_and_match.json").read_text()):
            left, right = (self.documents[pair[key]] for key in ("left", "right"))
            self.assertNotEqual(left["id"], right["id"])
            self.assertEqual(left["family"], right["family"])
            self.assertEqual(left["id"][0], right["id"][0])
            key = frozenset((left["id"], right["id"]))
            self.assertNotIn(key, seen_pairs)
            seen_pairs.add(key)

        seen_cases = set()
        for case in json.loads((CORPUS / "publication.json").read_text()):
            self.assertNotIn(case["id"], seen_cases)
            seen_cases.add(case["id"])
            self.assertIsNotNone(re.fullmatch(r"r_[a-z0-9]{16}", case["record_id"]))
            documents = {ref: self.documents[ref] for ref in case["documents"]}
            expected = case["expect"]
            self.assertEqual(expected["listed"], expected["detail_status"] == 200)
            self.assertEqual(
                expected["separate_estimates"],
                sorted({
                    entry["claim"]["lower_bound"]
                    for ref in expected["reviewed_documents"] for entry in documents[ref]["gold"]
                }),
            )
            if expected.get("unaffected_document"):
                self.assertIn(expected["unaffected_document"], documents)
