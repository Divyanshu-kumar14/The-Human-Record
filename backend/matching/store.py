"""Internal reviewer operations. The caller supplies the authenticated reviewer identity."""

from contextlib import contextmanager
from typing import NamedTuple
from unicodedata import normalize
from uuid import UUID

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .accounts import compare, count_origins

_REVIEW_LOCK = 0x5448524D41544348
_MAX_SUGGESTIONS = 20


class ClaimRef(NamedTuple):
    claim_id: UUID
    revision: int


class IncidentRef(NamedTuple):
    incident_id: UUID
    revision: int


class ReviewConflict(ValueError):
    pass


@contextmanager
def _review(db):
    # Serialize this staffed queue's topology writes until the reviewer API needs finer locks.
    with db.transaction(), db.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (_REVIEW_LOCK,))
        yield cur


def _claim(cur, ref, *, lock=False):
    row = cur.execute("""
        SELECT * FROM evidence.claim_revisions WHERE (claim_id, revision) = (%s, %s)
        """ + (" FOR UPDATE" if lock else ""), ref).fetchone()
    if row is None:
        raise ReviewConflict("claim_not_found")
    return row


def _incident(cur, ref):
    row = cur.execute("""
        SELECT * FROM evidence.incidents
        WHERE (incident_id, revision) = (%s, %s) AND merged_into IS NULL FOR UPDATE
        """, ref).fetchone()
    if row is None:
        raise ReviewConflict("incident_changed")
    return row


def _normalize_alias(label):
    return normalize("NFC", " ".join((label or "").casefold().split()))


def _match_inputs(cur, claim):
    alias = _normalize_alias(claim["coarse_region"])
    row = cur.execute("SELECT place_key FROM evidence.coarse_place_aliases WHERE alias = %s", (alias,)).fetchone()
    start, end = claim["event_start"], claim["event_end"]
    return (row["place_key"] if row else None, start if end is not None else None, end)


def suggest(db, claim, *, limit=10):
    """Return review candidates using only approved aliases and bounded coarse dates."""
    if type(limit) is not int or not 1 <= limit <= _MAX_SUGGESTIONS:
        raise ValueError("invalid_suggestion_limit")
    with db.cursor(row_factory=dict_row) as cur:
        row = _claim(cur, claim)
        if row["scope"] != "incident":
            return []
        place, start, end = _match_inputs(cur, row)
        if place is None and start is None:
            return []
        return cur.execute("""
            WITH input AS (
                SELECT %s::text AS place_key,
                       CASE WHEN %s::date IS NOT NULL THEN daterange(%s::date, %s::date, '[]') END AS event_window
            )
            SELECT i.incident_id, i.revision, p.label AS place,
                   COALESCE(i.place_key = q.place_key, false) AS reviewed_place_match,
                   COALESCE(i.event_window && q.event_window, false) AS coarse_date_overlap
            FROM evidence.incidents i CROSS JOIN input q
            LEFT JOIN evidence.coarse_places p ON p.place_key = i.place_key
            WHERE i.merged_into IS NULL
              AND (i.place_key = q.place_key OR i.event_window && q.event_window)
              AND (i.place_key IS NULL OR q.place_key IS NULL OR i.place_key = q.place_key)
              AND (i.event_window IS NULL OR q.event_window IS NULL OR i.event_window && q.event_window)
              AND NOT EXISTS (
                 SELECT 1 FROM evidence.match_decisions d
                 WHERE (d.claim_id, d.claim_revision) = (%s, %s)
                   AND (d.action = 'retract' OR (
                       d.action = 'reject'
                       AND (d.incident_id, d.incident_revision) = (i.incident_id, i.revision)
                   ))
              )
              AND NOT EXISTS (
                 SELECT 1 FROM evidence.incident_claims m
                 WHERE m.claim_id = %s AND m.closed_by IS NULL AND m.incident_id = i.incident_id
              )
              AND EXISTS (
                 SELECT 1 FROM evidence.incident_claims m
                 WHERE m.incident_id = i.incident_id AND m.closed_by IS NULL
              )
            ORDER BY reviewed_place_match DESC, coarse_date_overlap DESC, i.incident_id
            LIMIT %s
            """, (place, start, start, end, *claim, claim.claim_id, limit)).fetchall()


def duplicate_candidates(db, claim, *, limit=10):
    """Surface possible duplicate claims across sources without ever auto-merging."""
    if type(limit) is not int or not 1 <= limit <= _MAX_SUGGESTIONS:
        raise ValueError("invalid_suggestion_limit")
    with db.cursor(row_factory=dict_row) as cur:
        row = _claim(cur, claim)
        return cur.execute("""
            WITH my_hashes AS (
                SELECT DISTINCT v.normalized_sha256
                FROM evidence.claim_evidence ce
                JOIN evidence.evidence_spans s USING (span_id)
                JOIN evidence.document_versions v USING (version_id)
                WHERE (ce.claim_id, ce.claim_revision) = (%s, %s)
                  AND v.normalized_sha256 IS NOT NULL
            )
            SELECT c.claim_id, c.revision, c.harm_type, c.coarse_region, c.event_start, c.event_end,
                   EXISTS (
                       SELECT 1 FROM evidence.claim_evidence ce
                       JOIN evidence.evidence_spans s USING (span_id)
                       JOIN evidence.document_versions v USING (version_id)
                       JOIN my_hashes mh ON mh.normalized_sha256 = v.normalized_sha256
                       WHERE (ce.claim_id, ce.claim_revision) = (c.claim_id, c.revision)
                   ) AS shared_document_hash,
                   (c.harm_type = %s AND lower(coalesce(c.coarse_region, '')) = lower(coalesce(%s, ''))
                    AND coalesce(c.coarse_region, '') <> ''
                    AND %s::date IS NOT NULL AND c.event_start IS NOT NULL
                    AND daterange(c.event_start, coalesce(c.event_end, c.event_start), '[]')
                        && daterange(%s::date, coalesce(%s::date, %s::date), '[]')) AS region_date_harm_overlap
            FROM evidence.latest_claim_revisions c
            WHERE c.claim_id <> %s
              AND (
                  EXISTS (
                      SELECT 1 FROM evidence.claim_evidence ce
                      JOIN evidence.evidence_spans s USING (span_id)
                      JOIN evidence.document_versions v USING (version_id)
                      JOIN my_hashes mh ON mh.normalized_sha256 = v.normalized_sha256
                      WHERE (ce.claim_id, ce.claim_revision) = (c.claim_id, c.revision)
                  )
                  OR (c.harm_type = %s AND lower(coalesce(c.coarse_region, '')) = lower(coalesce(%s, ''))
                      AND coalesce(c.coarse_region, '') <> ''
                      AND %s::date IS NOT NULL AND c.event_start IS NOT NULL
                      AND daterange(c.event_start, coalesce(c.event_end, c.event_start), '[]')
                          && daterange(%s::date, coalesce(%s::date, %s::date), '[]'))
              )
            ORDER BY shared_document_hash DESC, region_date_harm_overlap DESC, c.claim_id
            LIMIT %s
            """, (
            *claim,
            row["harm_type"], row["coarse_region"], row["event_start"], row["event_start"], row["event_end"], row["event_start"],
            claim.claim_id,
            row["harm_type"], row["coarse_region"], row["event_start"], row["event_start"], row["event_end"], row["event_start"],
            limit,
        )).fetchall()


def _create_incident(cur, claim):
    place, start, end = _match_inputs(cur, claim)
    row = cur.execute("""
        INSERT INTO evidence.incidents (place_key, event_window)
        VALUES (%s, CASE WHEN %s::date IS NOT NULL THEN daterange(%s::date, %s::date, '[]') END)
        RETURNING incident_id, revision
        """, (place, start, start, end)).fetchone()
    return IncidentRef(**row)


def _advance(cur, ref, merged_into=None):
    row = cur.execute("""
        UPDATE evidence.incidents SET revision = revision + 1, merged_into = %s
        WHERE incident_id = %s RETURNING incident_id, revision
        """, (merged_into, ref.incident_id)).fetchone()
    return IncidentRef(**row)


def _decision(cur, action, reviewer, reason, *, claim=None, incident=None, destination=None):
    return cur.execute("""
        INSERT INTO evidence.match_decisions (
            action, reviewer, reason, claim_id, claim_revision, incident_id,
            incident_revision, new_incident_id, new_incident_revision
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING decision_id
        """, (action, reviewer, reason, *(claim or (None, None)),
              *(incident or (None, None)), *(destination or (None, None)))).fetchone()["decision_id"]


def _membership(cur, claim_id):
    return cur.execute("""
        SELECT m.incident_id, i.revision, m.claim_revision, m.membership_id
        FROM evidence.incident_claims m JOIN evidence.incidents i USING (incident_id)
        WHERE m.claim_id = %s AND m.closed_by IS NULL
        """, (claim_id,)).fetchone()


def _add_membership(cur, incident_id, claim, decision):
    cur.execute("""
        INSERT INTO evidence.incident_claims (incident_id, claim_id, claim_revision, opened_by)
        VALUES (%s, %s, %s, %s)
        """, (incident_id, *claim, decision))


def _close_membership(cur, membership_id, decision):
    cur.execute("UPDATE evidence.incident_claims SET closed_by = %s WHERE membership_id = %s",
                (decision, membership_id))


def review_match(db, claim, action, *, reviewer, reason, incident=None, expected_decision=None):
    """Review an exact draft against the incident revision seen by the reviewer."""
    if action not in ("create", "attach", "hold", "reject"):
        raise ValueError("invalid_match_action")
    if (action == "create" and incident is not None
            or action in ("attach", "reject") and incident is None):
        raise ValueError("invalid_match_target")
    with _review(db) as cur:
        row = _claim(cur, claim, lock=True)
        current = cur.execute("""
            SELECT max(revision) AS revision FROM evidence.claim_revisions WHERE claim_id = %s
            """, (claim.claim_id,)).fetchone()["revision"]
        previous = cur.execute("""
            SELECT max(decision_id) AS decision_id, bool_or(action = 'retract') AS retracted
            FROM evidence.match_decisions WHERE (claim_id, claim_revision) = (%s, %s)
            """, claim).fetchone()
        if current != claim.revision or previous["decision_id"] != expected_decision or previous["retracted"]:
            raise ReviewConflict("claim_review_changed")
        active = _membership(cur, claim.claim_id)
        if incident is not None:
            _incident(cur, incident)
        if active is not None and (
            action != "attach" or incident.incident_id != active["incident_id"]
            or claim.revision <= active["claim_revision"]
        ):
            raise ReviewConflict("claim_already_attached")
        if action in ("create", "attach") and row["scope"] != "incident":
            raise ReviewConflict("claim_scope_is_not_incident")
        if action == "create":
            incident = _create_incident(cur, row)
        if action == "attach":
            incident = _advance(cur, incident)
        decision = _decision(cur, action, reviewer, reason, claim=claim, incident=incident)
        if action in ("create", "attach"):
            if active is not None:
                _close_membership(cur, active["membership_id"], decision)
            _add_membership(cur, incident.incident_id, claim, decision)
        return decision, incident


def retract_claim(db, claim, incident, *, reviewer, reason):
    """Remove the exact affected account while retaining its evidence and other accounts."""
    with _review(db) as cur:
        _incident(cur, incident)
        active = _membership(cur, claim.claim_id)
        if (active is None or active["incident_id"] != incident.incident_id
                or active["claim_revision"] != claim.revision):
            raise ReviewConflict("claim_membership_changed")
        incident = _advance(cur, incident)
        decision = _decision(cur, "retract", reviewer, reason, claim=claim, incident=incident)
        _close_membership(cur, active["membership_id"], decision)
        return decision, incident


def _move_memberships(cur, source, target, decision, claim_ids=None):
    cur.execute("""
        WITH moved AS (
            UPDATE evidence.incident_claims SET closed_by = %s
            WHERE incident_id = %s AND closed_by IS NULL
              AND (%s::uuid[] IS NULL OR claim_id = ANY(%s::uuid[]))
            RETURNING claim_id, claim_revision
        )
        INSERT INTO evidence.incident_claims (incident_id, claim_id, claim_revision, opened_by)
        SELECT %s, claim_id, claim_revision, %s FROM moved
        """, (decision, source, claim_ids, claim_ids, target, decision))


def merge_incidents(db, source, target, *, reviewer, reason):
    """Retire the source after an explicit reviewed merge and carry its accounts forward."""
    if source.incident_id == target.incident_id:
        raise ValueError("same_incident")
    with _review(db) as cur:
        _incident(cur, source)
        _incident(cur, target)
        source = _advance(cur, source, target.incident_id)
        target = _advance(cur, target)
        decision = _decision(cur, "merge", reviewer, reason, incident=source, destination=target)
        _move_memberships(cur, source.incident_id, target.incident_id, decision)
        return decision, source, target


def split_incident(db, source, claims, *, anchor, reviewer, reason):
    """Move selected exact claim revisions into a new incident with a reviewed anchor."""
    claims = set(claims)
    if anchor not in claims:
        raise ValueError("split_anchor_not_selected")
    with _review(db) as cur:
        _incident(cur, source)
        members = {
            ClaimRef(row["claim_id"], row["claim_revision"])
            for row in cur.execute("""
                SELECT claim_id, claim_revision FROM evidence.incident_claims
                WHERE incident_id = %s AND closed_by IS NULL
                """, (source.incident_id,))
        }
        if not claims < members:
            raise ReviewConflict("split_requires_current_subset")
        target = _create_incident(cur, _claim(cur, anchor))
        source = _advance(cur, source)
        decision = _decision(cur, "split", reviewer, reason, incident=source, destination=target)
        _move_memberships(cur, source.incident_id, target.incident_id, decision,
                          [claim.claim_id for claim in claims])
        return decision, source, target


def review_lineage(db, claim, span_id, *, origin_id, dependency, reviewer, reason, expected_review=None):
    """Record the reviewed underlying origin for one exact evidence link, or record uncertainty."""
    with _review(db) as cur:
        previous = cur.execute("""
            SELECT max(lineage_id) AS lineage_id FROM evidence.lineage_reviews
            WHERE (claim_id, claim_revision, span_id) = (%s, %s, %s)
            """, (*claim, span_id)).fetchone()["lineage_id"]
        if previous != expected_review:
            raise ReviewConflict("lineage_review_changed")
        row = cur.execute("""
            INSERT INTO evidence.lineage_reviews (
                claim_id, claim_revision, span_id, origin_id, dependency, reviewer, reason
            ) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING lineage_id
            """, (*claim, span_id, origin_id, dependency, reviewer, reason)).fetchone()
        active = _membership(cur, claim.claim_id)
        if active and active["claim_revision"] == claim.revision:
            _advance(cur, IncidentRef(active["incident_id"], active["revision"]))
        return row["lineage_id"]


def assess_incident(db, incident, focus, *, reviewer, reason):
    with _review(db) as cur:
        _incident(cur, incident)
        accounts = {
            ClaimRef(row["claim_id"], row["revision"]): row
            for row in cur.execute("""
                SELECT c.* FROM evidence.incident_claims m JOIN evidence.claim_revisions c
                  ON (m.claim_id, m.claim_revision) = (c.claim_id, c.revision)
                WHERE m.incident_id = %s AND m.closed_by IS NULL ORDER BY c.claim_id
                """, (incident.incident_id,))
        }
        if focus not in accounts:
            raise ReviewConflict("claim_membership_changed")
        aliases = {ref: _normalize_alias(row["coarse_region"]) for ref, row in accounts.items()}
        reviewed_places = cur.execute("""
            SELECT alias, place_key FROM evidence.coarse_place_aliases WHERE alias = ANY(%s)
            """, (list(set(aliases.values()) - {""}),))
        place_keys = {row["alias"]: row["place_key"] for row in reviewed_places}
        focus_place = place_keys.get(aliases[focus])
        comparisons = {
            ref: "incomparable" if focus_place and place_keys.get(aliases[ref], focus_place) != focus_place
            else compare(accounts[focus], row)
            for ref, row in accounts.items() if ref != focus
        }
        evidence = cur.execute("""
            SELECT e.*, v.document_id, v.normalized_sha256, lineage.lineage_id, lineage.origin_id
            FROM evidence.incident_claims m JOIN evidence.claim_evidence e
              ON (m.claim_id, m.claim_revision) = (e.claim_id, e.claim_revision)
            JOIN evidence.evidence_spans s USING (span_id)
            JOIN evidence.document_versions v USING (version_id)
            LEFT JOIN LATERAL (
                SELECT lineage_id, origin_id FROM evidence.lineage_reviews lr
                WHERE (lr.claim_id, lr.claim_revision, lr.span_id) = (e.claim_id, e.claim_revision, e.span_id)
                ORDER BY lineage_id DESC LIMIT 1
            ) lineage ON true
            WHERE m.incident_id = %s AND m.closed_by IS NULL
            """, (incident.incident_id,)).fetchall()
        origins = count_origins([
            row for row in evidence if row["relationship"] == "supports"
            and ((ref := ClaimRef(row["claim_id"], row["claim_revision"])) == focus or comparisons[ref] == "agree")
        ])
        count = origins["reviewed_independent_origins"]
        support = "independently_corroborated" if count >= 2 else "single_origin" if count else "insufficient_evidence"
        contention = (
            "disputed" if "disputed" in comparisons.values()
            else "incomparable" if {"incomparable", "unresolved"}.intersection(comparisons.values())
            else "no_conflict_identified"
        )
        result = {
            **origins, "support": support, "contention": contention,
            "comparisons": [
                {"claim_id": str(ref.claim_id), "revision": ref.revision, "relationship": label}
                for ref, label in comparisons.items()
            ],
            "lineage_reviews": sorted(row["lineage_id"] for row in evidence if row["lineage_id"] is not None),
        }
        row = cur.execute("""
            INSERT INTO evidence.incident_assessments (
                incident_id, incident_revision, claim_id, claim_revision, reviewer, reason, result
            ) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING assessment_id
            """, (*incident, *focus, reviewer, reason, Jsonb(result))).fetchone()
        return row["assessment_id"], result


def review_attribution(db, incident, *, actor_label, proposition, status, links, reviewer, reason,
                       expected_review=None):
    """Record a distinct proposition with evidence explicitly reviewed for attribution."""
    if not links or len({span for span, _, _ in links}) != len(links):
        raise ValueError("attribution_requires_unique_evidence")
    with _review(db) as cur:
        _incident(cur, incident)
        previous = cur.execute("""
            SELECT max(attribution_id) AS attribution_id FROM evidence.current_attribution_reviews
            WHERE (incident_id, actor_label, proposition) = (%s, %s, %s)
            """, (incident.incident_id, actor_label, proposition)).fetchone()["attribution_id"]
        if previous != expected_review:
            raise ReviewConflict("attribution_review_changed")
        spans = {row["span_id"]: row for row in cur.execute("""
            SELECT s.span_id, v.document_id, v.normalized_sha256
            FROM evidence.evidence_spans s JOIN evidence.document_versions v USING (version_id)
            WHERE s.span_id = ANY(%s)
            """, ([span for span, _, _ in links],))}
        if len(spans) != len(links):
            raise ReviewConflict("attribution_evidence_missing")
        supporting = [spans[span] | {"origin_id": origin} for span, origin, role in links if role == "supports"]
        if status == "independently_corroborated" and count_origins(supporting)["reviewed_independent_origins"] < 2:
            raise ReviewConflict("attribution_requires_independent_origins")
        review = cur.execute("""
            INSERT INTO evidence.attribution_reviews (
                incident_id, incident_revision, actor_label, proposition, status, reviewer, reason
            ) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING attribution_id
            """, (*incident, actor_label, proposition, status, reviewer, reason)).fetchone()["attribution_id"]
        cur.executemany("""
            INSERT INTO evidence.attribution_evidence (attribution_id, span_id, origin_id, relationship)
            VALUES (%s, %s, %s, %s)
            """, [(review, span, origin, role) for span, origin, role in links])
        return review
