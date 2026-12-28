import copy
import os
import unittest
from uuid import uuid4

import psycopg
from psycopg import errors
from psycopg.rows import dict_row

from backend.evaluation.evaluate import load_split
from backend.matching.accounts import compare
from backend.matching.evaluate import evaluate, insert_account, seed_fixture
from backend.matching.store import (
    IncidentRef, ReviewConflict, assess_incident, merge_incidents, retract_claim,
    review_attribution, review_lineage, review_match, split_incident, suggest,
)
from backend.migrate import migrate

REVIEW = {"reviewer": "test reviewer", "reason": "synthetic regression"}


class MatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dsn = os.environ.get("TEST_DATABASE_URL")
        if not dsn:
            raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
        migrate(dsn)
        cls.dsn = dsn
        cls.documents = {doc["id"]: doc for doc in load_split("held_out")[0]}

    def setUp(self):
        self.db = psycopg.connect(self.dsn, row_factory=dict_row)
        self.addCleanup(self.db.close)

    def _seed(self):
        self.policy = seed_fixture(self.db)

    def _account(self, key, place="Area J", **fields):
        return insert_account(self.db, self.policy, self.documents[key], place=place, **fields)

    def _current(self, incident):
        return IncidentRef(**self.db.execute("""
            SELECT incident_id, revision FROM evidence.incidents WHERE incident_id = %s
            """, (incident.incident_id,)).fetchone())

    def _assessments(self):
        return self.db.execute("SELECT count(*) AS n FROM evidence.current_incident_assessments").fetchone()["n"]

    def _attributions(self):
        return self.db.execute("SELECT count(*) AS n FROM evidence.current_attribution_reviews").fetchone()["n"]

    def test_alias_overlap_and_unresolved_choices_never_move_accounts(self):
        self._seed()
        seed, _ = self._account("h01")
        candidate, _ = self._account("h02", "  AREA   J district ")
        different_place, _ = self._account("h03", "Area K")
        outside_date, _ = self._account("h34")
        missing_place, _ = self._account("h05", None)
        aggregate, _ = self._account("h06")
        _, incident = review_match(self.db, seed, "create", **REVIEW)
        suggestions = suggest(self.db, candidate, limit=1)
        self.assertEqual(len(suggestions), 1)
        self.assertTrue(suggestions[0]["reviewed_place_match"])
        self.assertTrue(suggestions[0]["coarse_date_overlap"])
        self.assertEqual(suggest(self.db, outside_date), [])
        self.assertEqual(suggest(self.db, different_place), [])
        self.assertFalse(suggest(self.db, missing_place)[0]["reviewed_place_match"])
        self.assertEqual(suggest(self.db, aggregate), [])
        with self.assertRaisesRegex(ReviewConflict, "scope"):
            review_match(self.db, aggregate, "attach", incident=incident, **REVIEW)
        held, _ = review_match(self.db, candidate, "hold", **REVIEW)
        with self.assertRaisesRegex(ReviewConflict, "claim_review_changed"):
            review_match(self.db, candidate, "reject", incident=incident, **REVIEW)
        rejected, _ = review_match(self.db, candidate, "reject", incident=incident,
                                   expected_decision=held, **REVIEW)
        self.assertEqual(suggest(self.db, candidate), [])
        _, incident = review_match(self.db, candidate, "attach", incident=incident,
                                   expected_decision=rejected, **REVIEW)
        self.assertEqual(incident.revision, 2)

    def test_attach_multiple_exact_accounts_retract_only_the_affected_claim(self):
        self._seed()
        seed, seed_span = self._account("h01")
        copy_claim, copy_span = self._account("h02")
        competing, _ = self._account("h03")
        independent, separate_span = self._account("h40")
        unknown, unknown_span = self._account("h05")
        _, incident = review_match(self.db, seed, "create", **REVIEW)
        for claim in (copy_claim, competing, independent, unknown):
            _, incident = review_match(self.db, claim, "attach", incident=incident, **REVIEW)
        self.assertEqual(suggest(self.db, seed), [])
        origin = uuid4()
        initial = review_lineage(self.db, seed, seed_span, origin_id=origin,
                                 dependency="original_reporting", **REVIEW)
        review_lineage(self.db, copy_claim, copy_span, origin_id=origin, dependency="wire", **REVIEW)
        review_lineage(self.db, unknown, unknown_span, origin_id=None, dependency="circular", **REVIEW)
        incident = self._current(incident)
        _, one_origin = assess_incident(self.db, incident, seed, **REVIEW)
        self.assertEqual(one_origin["support"], "single_origin")
        self.assertEqual(one_origin["unresolved_evidence_spans"], 2)
        self.assertEqual(one_origin["contention"], "disputed")

        review_lineage(self.db, independent, separate_span, origin_id=uuid4(),
                       dependency="original_reporting", **REVIEW)
        self.assertEqual(self._assessments(), 0)
        with self.assertRaisesRegex(ReviewConflict, "incident_changed"):
            assess_incident(self.db, incident, seed, **REVIEW)
        incident = self._current(incident)
        _, result = assess_incident(self.db, incident, seed, **REVIEW)
        self.assertEqual(result["reviewed_independent_origins"], 2)
        self.assertEqual(result["support"], "independently_corroborated")
        self.assertEqual({entry["relationship"] for entry in result["comparisons"]}, {"agree", "disputed"})
        self.assertEqual(self._assessments(), 1)
        with self.assertRaisesRegex(ReviewConflict, "lineage_review_changed"):
            review_lineage(self.db, seed, seed_span, origin_id=None, dependency="unknown", **REVIEW)
        with self.assertRaises(errors.CheckViolation), self.db.transaction():
            self.db.execute("UPDATE evidence.lineage_reviews SET reason = 'replacement' WHERE lineage_id = %s", (initial,))
        _, incident = retract_claim(self.db, competing, incident, **REVIEW)
        self.assertEqual(suggest(self.db, competing), [])
        self.assertEqual(self._assessments(), 0)
        with self.assertRaises(errors.CheckViolation), self.db.transaction():
            self.db.execute("DELETE FROM evidence.incident_claims WHERE claim_id = %s", (competing.claim_id,))
        _, remaining = assess_incident(self.db, incident, seed, **REVIEW)
        self.assertEqual(remaining["contention"], "no_conflict_identified")
        self.assertEqual(len(remaining["comparisons"]), 3)
        with self.assertRaisesRegex(ReviewConflict, "claim_review_changed"):
            review_match(self.db, competing, "attach", incident=incident, **REVIEW)

    def test_merge_and_split_preserve_provenance_without_transitive_writes(self):
        self._seed()
        a, a_span = self._account("h01")
        b, b_span = self._account("h04")
        c, _ = self._account("h05")
        _, first = review_match(self.db, a, "create", **REVIEW)
        _, second = review_match(self.db, b, "create", **REVIEW)
        _, third = review_match(self.db, c, "create", **REVIEW)
        self.assertIn(second.incident_id, {row["incident_id"] for row in suggest(self.db, a)})
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM evidence.incidents").fetchone()["n"], 3)
        assess_incident(self.db, first, a, **REVIEW)
        assess_incident(self.db, second, b, **REVIEW)
        review_attribution(self.db, first, actor_label="Fictional Group A", proposition="Alleged involvement",
                           status="alleged", links=[(a_span, None, "supports")], **REVIEW)
        self.assertEqual((self._assessments(), self._attributions()), (2, 1))

        _, retired, merged = merge_incidents(self.db, second, first, **REVIEW)
        self.assertEqual((self._assessments(), self._attributions()), (0, 0))
        self.assertEqual(self._current(third), third)
        self.assertNotIn(retired.incident_id, {row["incident_id"] for row in suggest(self.db, a)})
        with self.assertRaisesRegex(ReviewConflict, "incident_changed"):
            split_incident(self.db, first, [b], anchor=b, **REVIEW)
        with self.assertRaisesRegex(ReviewConflict, "current_subset"):
            split_incident(self.db, merged, [a, b], anchor=b, **REVIEW)
        assess_incident(self.db, merged, a, **REVIEW)
        _, remainder, divided = split_incident(self.db, merged, [b], anchor=b, **REVIEW)
        self.assertEqual(self._assessments(), 0)
        active = self.db.execute("""
            SELECT m.incident_id, m.claim_id, e.span_id FROM evidence.incident_claims m
            JOIN evidence.claim_evidence e ON (m.claim_id, m.claim_revision) = (e.claim_id, e.claim_revision)
            WHERE m.closed_by IS NULL
            """).fetchall()
        self.assertIn({"incident_id": remainder.incident_id, "claim_id": a.claim_id, "span_id": a_span}, active)
        self.assertIn({"incident_id": divided.incident_id, "claim_id": b.claim_id, "span_id": b_span}, active)
        self.assertEqual(self.db.execute("""
            SELECT count(*) AS n FROM evidence.incident_claims WHERE closed_by IS NOT NULL
            """).fetchone()["n"], 2)

    def test_occurrence_and_attribution_have_separate_evidence_reviews(self):
        self._seed()
        seed, seed_span = self._account("h01")
        other, other_span = self._account("h40")
        _, incident = review_match(self.db, seed, "create", **REVIEW)
        _, incident = review_match(self.db, other, "attach", incident=incident, **REVIEW)
        first_origin, second_origin = uuid4(), uuid4()
        review_lineage(self.db, seed, seed_span, origin_id=first_origin, dependency="original_reporting", **REVIEW)
        review_lineage(self.db, other, other_span, origin_id=second_origin, dependency="original_reporting", **REVIEW)
        incident = self._current(incident)
        _, result = assess_incident(self.db, incident, seed, **REVIEW)
        self.assertEqual(result["support"], "independently_corroborated")
        self.assertEqual(self._attributions(), 0)
        with self.assertRaisesRegex(ReviewConflict, "independent_origins"):
            review_attribution(self.db, incident, actor_label="Fictional Group A",
                               proposition="Alleged responsibility", status="independently_corroborated",
                               links=[(seed_span, None, "supports"), (other_span, None, "supports")], **REVIEW)

    def test_same_exact_body_does_not_count_as_two_origins(self):
        self._seed()
        first, span = self._account("h01")
        duplicate = copy.deepcopy(self.documents["h01"])
        duplicate["id"] = "extra-copy"
        second, duplicate_span = insert_account(self.db, self.policy, duplicate, place="Area J")
        _, incident = review_match(self.db, first, "create", **REVIEW)
        review_match(self.db, second, "attach", incident=incident, **REVIEW)
        for claim, link in ((first, span), (second, duplicate_span)):
            review_lineage(self.db, claim, link, origin_id=uuid4(), dependency="original_reporting", **REVIEW)
        _, assessment = assess_incident(self.db, self._current(incident), first, **REVIEW)
        self.assertEqual(assessment["reviewed_independent_origins"], 0)
        self.assertEqual(assessment["unresolved_origin_groups"], 1)

    def test_competing_cutoffs_and_incident_versus_aggregate_are_incomparable(self):
        def account(number):
            return self.documents[number]["gold"][0]["claim"] | {"scope_detail": None, "unit": "people"}

        self.assertEqual(compare(account("h06"), account("h07")), "incomparable")
        self.assertEqual(compare(account("h01"), account("h06")), "incomparable")
        self.assertEqual(compare(account("h01"), account("h03")), "disputed")

    def test_grouped_claims_with_conflicting_reviewed_places_remain_incomparable(self):
        self._seed()
        a, _ = self._account("h01")
        b, _ = self._account("h03", "Area K")
        _, incident = review_match(self.db, a, "create", **REVIEW)
        _, incident = review_match(self.db, b, "attach", incident=incident, **REVIEW)
        _, assessment = assess_incident(self.db, incident, a, **REVIEW)
        self.assertEqual(assessment["contention"], "incomparable")

    def test_distinct_scopes_from_one_document_keep_their_exact_evidence(self):
        self._seed()
        incident, first_span = self._account("h32")
        version = self.db.execute("SELECT version_id FROM evidence.evidence_spans WHERE span_id = %s",
                                  (first_span,)).fetchone()["version_id"]
        aggregate, second_span = self._account("h32", label_index=1, version_id=version)
        self.assertNotEqual(first_span, second_span)
        _, target = review_match(self.db, incident, "create", **REVIEW)
        with self.assertRaisesRegex(ReviewConflict, "scope"):
            review_match(self.db, aggregate, "attach", incident=target, **REVIEW)
        self.assertEqual(suggest(self.db, aggregate), [])

    def test_held_out_measures_only_adjudicated_proposals_and_reports_uncertainty(self):
        report = evaluate(self.db)
        self.assertEqual(report["wrong_match_proposals"]["numerator"], 1)
        self.assertEqual(report["wrong_match_proposals"]["denominator"], 4)
        self.assertEqual(report["automatic_merges"], 0)
        self.assertEqual(report["unresolved_lineage_pairs"], 3)
        self.assertEqual(report["false_independence_on_reviewed_shared_pairs"]["numerator"], 0)
