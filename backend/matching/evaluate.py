"""Replay the T07 held-out matching pairs in a disposable PostgreSQL database."""

from collections import Counter
from hashlib import sha256
import json
import os
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from ..evaluation.evaluate import CORPUS, load_split, rate
from ..migrate import migrate
from .accounts import count_origins
from .store import ClaimRef, review_lineage, review_match, suggest

_REVIEW = {"reviewer": "synthetic evaluator", "reason": "T07 held-out fixture replay"}
_PLACES = {
    "h01": "Area J", "h02": "Area J district", "h03": "Area J", "h04": "Area J",
    "h06": "Area J", "h07": "Area J", "h08": "Area J", "h40": "Area J",
}


def seed_fixture(db):
    policy = f"matching-fixture-{uuid4().hex}"
    db.execute("""
        INSERT INTO evidence.policy_versions (version, rules, effective_on, reason)
        VALUES (%s, '{}', '2000-01-01', 'Synthetic matching fixture')
        """, (policy,))
    db.execute("""
        INSERT INTO evidence.source_registry (source_id, organization, connector_type, policy_version, state, owner)
        VALUES (%s, 'Synthetic fixture', 'fixture', %s, 'active', 'Synthetic fixture')
        """, (policy, policy))
    db.execute("INSERT INTO evidence.coarse_places VALUES ('area-j', 'Area J'), ('area-k', 'Area K')")
    db.execute("""
        INSERT INTO evidence.coarse_place_aliases VALUES ('area j', 'area-j'),
            ('area j district', 'area-j'), ('area k', 'area-k')
        """)
    return policy


def insert_account(db, policy, document, *, place=None, claim_id=None, revision=1, label_index=0, version_id=None):
    """Persist one manually labeled account and its exact evidence span."""
    label = document["gold"][label_index]
    if version_id is None:
        text = document["text"]
        digest = sha256(text.encode()).digest()
        document_id = db.execute("""
            INSERT INTO evidence.documents (source_id, canonical_reference, original_reference)
            VALUES (%s, %s, %s) RETURNING document_id
            """, (policy, document["id"], document["id"])).fetchone()["document_id"]
        version_id = db.execute("""
            INSERT INTO evidence.document_versions (
                document_id, policy_version, content_sha256, normalized_sha256,
                normalized_length, normalization_version, parser_version, capture_status
            ) VALUES (%s, %s, %s, %s, %s, 'plain-nfc-1', 'fixture-1', 'normalized') RETURNING version_id
            """, (document_id, policy, digest, digest, len(text))).fetchone()["version_id"]
    span = db.execute("""
        INSERT INTO evidence.evidence_spans (version_id, start_offset, end_offset, sensitivity)
        VALUES (%s, %s, %s, 'internal') RETURNING span_id
        """, (version_id, label["start"], label["end"])).fetchone()["span_id"]
    values = label["claim"] | {
        "policy_version": policy, "coarse_region": place, "claim_id": claim_id or uuid4(), "revision": revision,
    }
    ref = ClaimRef(**db.execute(sql.SQL("""
        INSERT INTO evidence.claim_revisions ({}) VALUES ({}) RETURNING claim_id, revision
        """).format(sql.SQL(", ").join(map(sql.Identifier, values)),
                    sql.SQL(", ").join(sql.Placeholder() for _ in values)), tuple(values.values())).fetchone())
    db.execute("""INSERT INTO evidence.claim_evidence (claim_id, claim_revision, span_id, relationship)
                  VALUES (%s, %s, %s, 'supports')""", (*ref, span))
    return ref, span


def evaluate(db):
    documents, digest = load_split("held_out")
    by_id = {doc["id"]: doc for doc in documents}
    labels = (CORPUS / "lineage_and_match.json").read_bytes()
    pairs = [pair for pair in json.loads(labels) if pair["left"] in by_id and pair["right"] in by_id]
    totals = Counter()
    results = []
    for pair in pairs:
        with db.transaction(force_rollback=True):
            policy = seed_fixture(db)
            left, right = (by_id[pair[side]] for side in ("left", "right"))
            totals[pair["origin"]] += 1
            candidate = False
            comparable = left["scope"] == right["scope"] == "incident" and left["eligible"] and right["eligible"]
            refs = {}
            if comparable:
                for document in (left, right):
                    refs[document["id"]] = insert_account(db, policy, document, place=_PLACES.get(document["id"]))
                decision, incident = review_match(db, refs[left["id"]][0], "create", **_REVIEW)
                candidate = any(row["incident_id"] == incident.incident_id
                                for row in suggest(db, refs[right["id"]][0]))
                if pair["match"] == "same_incident":
                    totals["same_incident"] += 1
                    totals["correct_candidates"] += candidate
                if candidate and pair["match"] in ("same_incident", "separate_incidents"):
                    totals["adjudicated_candidates"] += 1
                    totals["wrong_candidates"] += pair["match"] == "separate_incidents"
                if candidate and pair["match"] == "unresolved":
                    totals["unresolved_candidates"] += 1
                totals["automatic_merges"] += db.execute("""
                    SELECT count(*) AS n FROM evidence.match_decisions
                    WHERE action = 'merge' AND decision_id > %s
                    """, (decision,)).fetchone()["n"]
            if pair["origin"] == "shared" and left["eligible"] and right["eligible"]:
                origin = uuid4()
                for document in (left, right):
                    ref, span_id = refs[document["id"]] if comparable else insert_account(
                        db, policy, document, place=_PLACES.get(document["id"])
                    )
                    review_lineage(db, ref, span_id, origin_id=origin, dependency="shared_statement", **_REVIEW)
                evidence = db.execute("""
                    SELECT l.origin_id, l.span_id, v.document_id, v.normalized_sha256
                    FROM evidence.lineage_reviews l JOIN evidence.evidence_spans s USING (span_id)
                    JOIN evidence.document_versions v USING (version_id)
                    JOIN evidence.documents d USING (document_id)
                    WHERE d.source_id = %s
                    """, (policy,)).fetchall()
                totals["reviewed_shared_pairs"] += 1
                totals["false_independence"] += count_origins(evidence)["reviewed_independent_origins"] > 1
            results.append({
                "left": left["id"], "right": right["id"], "gold": pair["match"],
                "candidate": candidate if comparable else None, "lineage": pair["origin"],
            })
    return {
        "held_out_corpus_sha256": digest, "pair_labels_sha256": sha256(labels).hexdigest(),
        "method": "coarse-place-and-date-1",
        "pairs": results,
        "wrong_match_proposals": rate(totals["wrong_candidates"], totals["adjudicated_candidates"]),
        "same_incident_suggestion_rate": rate(totals["correct_candidates"], totals["same_incident"]),
        "unresolved_match_suggestions": totals["unresolved_candidates"],
        "automatic_merges": totals["automatic_merges"],
        "unresolved_lineage_pairs": totals["unknown"],
        "false_independence_on_reviewed_shared_pairs": rate(totals["false_independence"], totals["reviewed_shared_pairs"]),
        "wrong_proposal_target_percent": 5,
    }


def main():
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        raise SystemExit("Set TEST_DATABASE_URL to an empty disposable PostgreSQL database.")
    migrate(dsn)
    with psycopg.connect(dsn, row_factory=dict_row) as db:
        print(json.dumps(evaluate(db), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
