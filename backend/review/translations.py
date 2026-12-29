"""Qualified private review of the two exact spans in a staged translation."""

import os
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb

from backend.client_policy import REVIEW_PREFIX
from backend.review.api import Action, Authorization, Key, execute
from backend.review.store import audit

router = APIRouter(prefix=REVIEW_PREFIX + "/translations")
Rating = Literal["pass", "fail", "uncertain"]


class TranslationReview(Action):
    reason: Literal["faithful", "incorrect", "insufficient_evidence"]
    meaning: Rating
    qualifiers: Rating
    source_dependence: Rating
    comparability: Rating
    transliteration: Rating


def qualified_pair(db, pair_id, actor):
    if os.environ.get("TRACKER_ENV", "demo") not in ("demo", "staging"):
        raise HTTPException(404, "translation_unavailable")
    pair = db.execute("""
        SELECT t.*, q.qualification_id
        FROM evidence.current_translation_pairs t
        JOIN evidence.translation_qualifications q USING (source_language)
        WHERE t.pair_id=%s AND q.actor_id=%s AND q.grant_version=%s AND q.revoked_at IS NULL
            AND q.expires_at>clock_timestamp()
        """, (pair_id, actor["actor_id"], actor["grant_version"])).fetchone()
    if not pair:
        raise HTTPException(403, "translation_qualification_required")
    return pair


def spans(db, pair):
    rows = db.execute("""
        SELECT s.version_id,s.span_id,s.start_offset,s.end_offset,
            substring(p.normalized_text FROM s.start_offset+1 FOR s.end_offset-s.start_offset) AS text
        FROM evidence.evidence_spans s JOIN evidence.document_version_content p USING (version_id)
        WHERE s.span_id IN (%s,%s)
        """, (pair["original_span_id"], pair["translated_span_id"])).fetchall()
    if len(rows) != 2 or any(not row["text"] or len(row["text"]) != row["end_offset"] - row["start_offset"]
                            for row in rows):
        raise HTTPException(409, "translation_spans_unavailable")
    return {row["span_id"]: row for row in rows}


@router.get("/{pair_id}")
def detail(pair_id: UUID, authorization: Authorization = None):
    def work(db, actor):
        pair = qualified_pair(db, pair_id, actor)
        evidence = spans(db, pair)
        outcomes = db.execute("""
            SELECT r.outcome FROM evidence.translation_reviews r
            JOIN evidence.translation_qualifications q USING (qualification_id,actor_id)
            JOIN evidence.review_principals a USING (actor_id,grant_version)
            WHERE r.pair_id=%s AND q.revoked_at IS NULL AND q.expires_at>clock_timestamp()
                AND a.expires_at>clock_timestamp() AND 'reviewer'=ANY(a.roles)
            """, (pair_id,)).fetchall()
        results = [row["outcome"] for row in outcomes]
        status = "evaluation_passed" if results.count("pass") >= 2 else "pending"
        if "hold" in results:
            status = "held"
        audit(db, actor["actor_id"], "reviewer", "translation_read", "evidence_access", pair_id)
        return {
            "pair_id": pair_id, "source_language": pair["source_language"], "target_language": "en",
            "original": evidence[pair["original_span_id"]], "translated": evidence[pair["translated_span_id"]],
            "transliteration": pair["transliteration"], "uncertainty": pair["uncertainty"], "status": status,
        }

    return execute(authorization, "reviewer", "translation_read", entity=pair_id, work=work)


@router.post("/{pair_id}/review")
def review(pair_id: UUID, body: TranslationReview, key: Key, authorization: Authorization = None):
    def work(db, actor):
        pair = qualified_pair(db, pair_id, actor)
        spans(db, pair)
        rubric = body.model_dump(exclude={"reason"})
        outcome = "pass" if body.reason == "faithful" and set(rubric.values()) == {"pass"} else "hold"
        result = db.execute("""
            INSERT INTO evidence.translation_reviews (pair_id,actor_id,qualification_id,rubric,outcome)
            VALUES (%s,%s,%s,%s,%s) RETURNING review_id,outcome
            """, (pair_id, actor["actor_id"], pair["qualification_id"], Jsonb(rubric), outcome)).fetchone()
        return result

    return execute(authorization, "reviewer", "translation_review", entity=pair_id, body=body, key=key, work=work)
