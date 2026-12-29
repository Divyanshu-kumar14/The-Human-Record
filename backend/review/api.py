"""Online-only, role-gated reviewer API."""

import os
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from backend.client_policy import REVIEW_PREFIX
from backend.matching import store as matching
from backend.operations import source_health
from backend.publication import store as publication
from . import auth, store
from .session import authorization as browser_authorization

router = APIRouter(prefix=REVIEW_PREFIX)
Authorization = Annotated[str | None, Depends(browser_authorization)]
Key = Annotated[UUID, Header(alias="Idempotency-Key")]
Reason = Literal["faithful", "incorrect", "insufficient_evidence", "safety", "source_change",
                 "correction", "policy_change", "matching", "lineage", "assessment", "access_change"]
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Text = Annotated[str, Field(max_length=240)]
Revision = Annotated[int, Field(gt=0, strict=True)]
Count = Annotated[int, Field(ge=0, le=9223372036854775807, strict=True)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Action(Strict):
    reason: Reason


class Versioned(Action):
    revision: Revision
    input_hash: Hash
    preview_hash: Hash


class Decision(Versioned):
    action: Literal["approve", "second_approve", "hold", "reject", "request_second"]
    expected_decision: UUID | None
    next_action: Literal["check_source", "compare_evidence", "resolve_safety", "reassess", "second_review"] | None = None


class Changes(Strict):
    harm_type: Literal["killed", "injured", "missing", "displaced", "other"] | None = None
    population: Literal["civilian", "non_civilian", "mixed", "unspecified"] | None = None
    population_detail: Text | None = None
    scope: Literal["incident", "aggregate", "contextual", "out_of_scope"] | None = None
    scope_detail: Text | None = None
    value_kind: Literal["exact", "range", "lower_bound", "upper_bound", "approximate",
                        "unquantified", "none_reported", "not_reported"] | None = None
    lower_bound: Count | None = None
    upper_bound: Count | None = None
    approximate_value: Count | None = None
    comparator: Literal["gte", "gt", "lte", "lt"] | None = None
    qualifier: Text | None = None
    original_expression: Text | None = None
    event_start: date | None = None
    event_end: date | None = None
    event_date_precision: Literal["day", "range", "approximate", "unknown"] | None = None
    event_date_note: Text | None = None
    period_start: date | None = None
    period_end: date | None = None
    coarse_region: Text | None = None


class Edit(Versioned):
    changes: Changes
    evidence: list[tuple[UUID, Literal["supports", "contradicts", "context"]]] | None = Field(default=None, min_length=1, max_length=24)


class Incident(Strict):
    incident_id: UUID
    revision: Revision

    def ref(self):
        return matching.IncidentRef(self.incident_id, self.revision)


class Claim(Strict):
    claim_id: UUID
    revision: Revision

    def ref(self):
        return matching.ClaimRef(self.claim_id, self.revision)


class Match(Versioned):
    action: Literal["create", "attach", "hold", "reject", "retract"]
    incident: Incident | None = None
    expected_decision: int | None = None


class Lineage(Versioned):
    span_id: UUID
    origin_id: UUID | None
    dependency: Literal["original_reporting", "wire", "shared_statement", "repost", "translation",
                        "interview", "derived_dataset", "circular", "unknown"]
    expected_review: int | None


class Assessment(Versioned):
    incident: Incident


class Topology(Action):
    action: Literal["merge", "split"]
    revision: Revision
    target: Incident | None = None
    claims: list[Claim] = Field(default_factory=list, max_length=100)
    anchor: Claim | None = None


class Attribution(Action):
    revision: Revision
    actor_label: Annotated[str, Field(min_length=1, max_length=120)]
    proposition: Annotated[str, Field(min_length=1, max_length=240)]
    status: Literal["alleged", "disputed", "insufficient_evidence", "independently_corroborated"]
    links: list[tuple[UUID, UUID | None, Literal["supports", "contradicts", "context"]]] = Field(min_length=1, max_length=24)
    expected_review: int | None


class Flag(Versioned):
    kind: Literal["safety", "source_change", "correction"]
    resolve: UUID | None = None


class Policy(Action):
    version: Annotated[str, Field(min_length=1, max_length=120)]
    expected_generation: UUID | None


class Access(Action):
    subject: Annotated[str, Field(min_length=1, max_length=255)]
    roles: list[Literal["worker", "reviewer", "publisher", "administrator", "moderator"]] = Field(max_length=5)
    expires_at: datetime
    expected_grant: UUID | None


def execute(authorization, role, operation, *, entity=None, body=None, key=None, work):
    dsn = os.environ.get("REVIEW_DATABASE_URL")
    if not dsn:
        raise HTTPException(503, "review_unavailable")
    actor = None
    audit_entity = entity if isinstance(entity, UUID) else None
    try:
        if not authorization or not authorization.startswith("Bearer ") or not 7 < len(authorization) <= 8192:
            raise HTTPException(401, "session_required")
        identity = auth.verify_token(authorization[7:])
        subject = identity.subject
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=3) as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
            db.execute("SET LOCAL statement_timeout = '10s'")
            if identity.auth_session_id is not None:
                if db.execute(
                    "SELECT 1 FROM evidence.review_revoked_sessions WHERE auth_session_id = %s",
                    (identity.auth_session_id,),
                ).fetchone():
                    raise HTTPException(401, "session_invalid")
            if identity.mode == "supabase":
                if identity.auth_session_id is None:
                    raise HTTPException(401, "session_invalid")
                try:
                    live = db.execute(
                        "SELECT evidence.supabase_session_active(%s::uuid, %s::uuid) AS active",
                        (subject, identity.auth_session_id),
                    ).fetchone()
                except psycopg.errors.UndefinedFunction:
                    raise HTTPException(503, "authentication_unavailable") from None
                if not live or live["active"] is not True:
                    raise HTTPException(401, "session_invalid")
            if body is not None:
                db.execute("SELECT pg_advisory_xact_lock(%s)", (matching._REVIEW_LOCK,))
            actor = db.execute("""
                SELECT actor_id, roles, grant_version, expires_at, expires_at > clock_timestamp() AS active
                FROM evidence.review_principals WHERE subject = %s FOR SHARE
                """, (subject,)).fetchone()
            if not actor or not actor["active"] or not set(role.split("|")).intersection(actor["roles"]):
                raise HTTPException(403, "role_required")
            role = next(r for r in role.split("|") if r in actor["roles"])
            if body is None:
                result = work(db, actor)
                if operation in ("detail_read", "correction_read"):
                    store.audit(db, actor["actor_id"], role, operation, "evidence_access", audit_entity)
                return result
            request_hash = store.digest({"operation": operation, "entity": entity, "body": body.model_dump(mode="json")})
            receipt = db.execute("""
                SELECT request_hash,result FROM evidence.review_receipts WHERE actor_id=%s AND idempotency_key=%s
                """, (actor["actor_id"], key)).fetchone()
            if receipt:
                if receipt["request_hash"] != request_hash:
                    raise HTTPException(409, "idempotency_key_conflict")
                return receipt["result"]
            result = store.json_value(work(db, actor))
            db.execute("INSERT INTO evidence.review_receipts VALUES (%s,%s,%s,%s,%s)",
                       (actor["actor_id"], key, request_hash, role, Jsonb(result)))
            before = {k: v for k, v in body.model_dump(mode="json").items()
                      if k in ("revision", "input_hash", "preview_hash", "expected_decision", "expected_generation",
                               "expected_grant", "expected_review", "expected_revision", "publication_hash")}
            # Only reference fields and controlled reason codes enter the audit log.
            after = {k: v for k, v in result.items() if k in (
                "decision_id", "claim_id", "revision", "incident_id", "lineage_id", "assessment_id",
                "attribution_id", "flag_id", "generation", "grant_version", "actor_id", "incidents",
                "version", "public_id", "state", "paused", "disposition")}
            store.audit(db, actor["actor_id"], role, operation + ("_" + body.action if hasattr(body, "action") else ""),
                        body.reason, audit_entity, before, after)
            return result
    except HTTPException as exc:
        failure = exc
    except matching.ReviewConflict as exc:
        failure = HTTPException(404 if str(exc) == "claim_not_found" else 409, str(exc))
    except (psycopg.errors.SerializationFailure, psycopg.errors.UniqueViolation):
        failure = HTTPException(409, "review_conflict")
    except (ValueError, psycopg.DataError, psycopg.IntegrityError):
        failure = HTTPException(422, "invalid_review")
    except psycopg.Error:
        failure = HTTPException(503, "review_unavailable")
    try:
        with psycopg.connect(dsn, connect_timeout=3) as db:
            store.audit(db, actor["actor_id"] if actor else None, ",".join(sorted(actor["roles"])) if actor else None,
                        operation + "_denied",
                        str(failure.detail), audit_entity)
    except psycopg.Error:
        pass
    raise failure


def versioned(db, claim_id, body):
    current = store.candidate(db, claim_id)
    store.check_version(current, body.revision, body.input_hash, body.preview_hash)
    return current


@router.get("/review-session")
def review_session(authorization: Authorization = None):
    return execute(authorization, "reviewer", "session_check", work=lambda db, actor: {"actor_id": actor["actor_id"], "roles": actor["roles"]})


@router.get("/reviews")
def queue(authorization: Authorization = None, limit: Annotated[int, Query(ge=1, le=50)] = 25,
          after_priority: Annotated[int, Query(ge=0, le=4)] = 0, after_id: UUID = UUID(int=0)):
    def read(db, actor):
        rows = db.execute("""
            WITH ranked AS (
                SELECT c.claim_id,c.revision,c.harm_type,c.population,
                    CASE WHEN EXISTS (SELECT 1 FROM evidence.review_flags f
                        WHERE f.claim_id=c.claim_id AND f.resolved_at IS NULL AND f.kind='safety')
                        OR EXISTS (SELECT 1 FROM evidence.review_evidence e
                        WHERE (e.claim_id,e.claim_revision)=(c.claim_id,c.revision) AND e.sensitivity='restricted') THEN 0
                    WHEN EXISTS (SELECT 1 FROM evidence.review_evidence e
                        WHERE (e.claim_id,e.claim_revision)=(c.claim_id,c.revision) AND NOT e.eligible)
                        OR EXISTS (SELECT 1 FROM evidence.source_followup_claims a
                            JOIN evidence.operator_source_followups j USING(job_id)
                            WHERE a.claim_id=c.claim_id AND j.state='pending')
                        OR EXISTS (SELECT 1 FROM evidence.review_flags f
                        WHERE f.claim_id=c.claim_id AND f.resolved_at IS NULL AND f.kind='source_change') THEN 1
                    WHEN EXISTS (SELECT 1 FROM evidence.review_flags f
                        WHERE f.claim_id=c.claim_id AND f.resolved_at IS NULL AND f.kind='correction') THEN 2
                    WHEN c.revision > 1 OR EXISTS (SELECT 1 FROM evidence.review_decisions d
                        CROSS JOIN evidence.review_policy p WHERE d.claim_id=c.claim_id
                        AND d.policy_generation<>p.generation) THEN 3 ELSE 4 END AS priority
                FROM evidence.latest_claim_revisions c
            )
            SELECT * FROM ranked WHERE (priority,claim_id) > (%s,%s) ORDER BY priority,claim_id LIMIT %s
            """, (after_priority, after_id, limit + 1)).fetchall()
        items = []
        for row in rows[:limit]:
            current = store.candidate(db, row["claim_id"])
            items.append(row | {"reason": ["safety", "source_change", "correction", "revision", "new_claim"][row["priority"]],
                                "review": store.approval_status(db, current)["state"], "blockers": current["blockers"]})
        return {"items": items, "next": {"after_priority": items[-1]["priority"],
                    "after_id": items[-1]["claim_id"]} if len(rows) > limit else None}
    return execute(authorization, "reviewer", "queue_read", work=read)


@router.get("/source-health")
def source_health_page(authorization: Authorization = None,
                       limit: Annotated[int, Query(ge=1, le=50)] = 25,
                       after: Annotated[str, Query(max_length=255)] = ""):
    return execute(authorization, "reviewer|administrator", "source_health_read",
                   work=lambda db, actor: source_health.sources(db, after, limit))


@router.get("/source-followups")
def source_followups(authorization: Authorization = None,
                     limit: Annotated[int, Query(ge=1, le=50)] = 25,
                     source_id: Annotated[str, Query(max_length=255)] = "",
                     after: Annotated[int, Query(ge=0)] = 0):
    return execute(authorization, "reviewer|administrator", "source_followups_read",
                   work=lambda db, actor: source_health.followups(db, source_id, after, limit))


@router.get("/source-followups/{job_id}/claims")
def source_followup_claims(job_id: int, authorization: Authorization = None,
                           limit: Annotated[int, Query(ge=1, le=50)] = 25,
                           after_claim: UUID = UUID(int=0), after_revision: Annotated[int, Query(ge=0)] = 0,
                           after_version: UUID = UUID(int=0)):
    return execute(authorization, "reviewer|administrator", "source_followup_claims_read",
                   work=lambda db, actor: source_health.affected(db, job_id, after_claim, after_revision, after_version, limit))


@router.get("/reviews/{claim_id}")
def detail(claim_id: UUID, authorization: Authorization = None):
    def read(db, actor):
        current = store.candidate(db, claim_id)
        current["review"] = store.approval_status(db, current)
        current["publication_detail"], _ = publication.inspect(db, current)
        current["publication"] = current["publication_detail"]["state"]
        current["lineage"] = db.execute("""
            SELECT l.claim_id,l.claim_revision,l.span_id,l.lineage_id,l.origin_id,l.dependency
            FROM evidence.lineage_reviews l JOIN evidence.review_evidence e ON e.lineage_id=l.lineage_id
            JOIN evidence.latest_claim_revisions c ON (e.claim_id,e.claim_revision)=(c.claim_id,c.revision)
            WHERE e.claim_id=ANY(%s::uuid[]) ORDER BY l.claim_id,l.span_id
            """, ([e["claim_id"] for e in current["refs"]["evidence"]],)).fetchall()
        current["assessments"] = db.execute("""
            SELECT a.assessment_id,a.claim_id,a.claim_revision,a.result
            FROM evidence.current_incident_assessments a
            WHERE a.incident_id=%s ORDER BY a.claim_id
            """, ((current["refs"]["incident"] or {}).get("incident_id"),)).fetchall()
        current["attributions"] = db.execute("""
            SELECT attribution_id,actor_label,proposition,status FROM evidence.current_attribution_reviews
            WHERE incident_id=%s ORDER BY attribution_id
            """, ((current["refs"]["incident"] or {}).get("incident_id"),)).fetchall()
        current["matches"] = matching.suggest(db, matching.ClaimRef(claim_id, current["claim"]["revision"]))
        current["excerpts"] = db.execute("""
            SELECT e.claim_id,e.span_id,e.version_id,substring(p.normalized_text FROM e.start_offset+1
                FOR least(e.end_offset-e.start_offset,1200)) AS excerpt
            FROM evidence.review_evidence e JOIN evidence.document_version_content p USING (version_id)
            JOIN evidence.latest_claim_revisions c ON (e.claim_id,e.claim_revision)=(c.claim_id,c.revision)
            WHERE e.span_id=ANY(%s::uuid[]) AND e.claim_id=ANY(%s::uuid[]) AND e.sensitivity='internal'
                AND e.screening='screened' AND e.source_state='active' AND e.retention_class='internal'
                AND NOT e.citation_unavailable AND e.content_available
                AND e.source_policy=e.captured_policy AND e.screened_policy=e.captured_policy AND e.latest_version_id=e.version_id
                AND e.screened_at > clock_timestamp()-make_interval(days=>e.retention_days)
            ORDER BY e.span_id LIMIT 24
            """, ([e["span_id"] for e in current["refs"]["evidence"]],
                  [e["claim_id"] for e in current["refs"]["evidence"]])).fetchall()
        current["accounts"] = db.execute("""
            SELECT claim_id,revision,harm_type,population,scope,value_kind,lower_bound::text,upper_bound::text,
                   approximate_value::text,qualifier,event_start,event_end,event_date_precision
            FROM evidence.latest_claim_revisions WHERE claim_id=ANY(%s::uuid[]) ORDER BY claim_id
            """, ([m["claim_id"] for m in current["refs"]["members"]],)).fetchall()
        return current
    return execute(authorization, "reviewer", "detail_read", entity=claim_id, work=read)


@router.get("/reviews/{claim_id}/duplicates")
def duplicate_candidates(claim_id: UUID, authorization: Authorization = None):
    def read(db, actor):
        current = store.candidate(db, claim_id)
        ref = matching.ClaimRef(claim_id, current["claim"]["revision"])
        return {"claim_id": claim_id, "revision": ref.revision,
                "candidates": matching.duplicate_candidates(db, ref),
                "auto_merge": False}
    return execute(authorization, "reviewer", "duplicates_read", entity=claim_id, work=read)


@router.get("/receipts/{key}")
def receipt(key: UUID, authorization: Authorization = None):
    def read(db, actor):
        row = db.execute("SELECT result FROM evidence.review_receipts WHERE actor_id=%s AND idempotency_key=%s AND role=ANY(%s)",
                         (actor["actor_id"], key, actor["roles"])).fetchone()
        if not row:
            raise HTTPException(404, "receipt_not_found")
        return row["result"]
    return execute(authorization, "reviewer|publisher|administrator|moderator", "receipt_read", work=read)


@router.post("/reviews/{claim_id}/decision")
def decision(claim_id: UUID, body: Decision, key: Key, authorization: Authorization = None):
    return execute(authorization, "reviewer", "decision", entity=claim_id, body=body, key=key,
                   work=lambda db, actor: store.decide(db, versioned(db, claim_id, body), actor, body.action,
                                                       body.reason, body.expected_decision, body.next_action))


@router.post("/claims/{claim_id}/revisions")
def revision(claim_id: UUID, body: Edit, key: Key, authorization: Authorization = None):
    return execute(authorization, "reviewer", "revision", entity=claim_id, body=body, key=key,
                   work=lambda db, actor: store.edit(db, versioned(db, claim_id, body),
                                                     body.changes.model_dump(exclude_unset=True), body.evidence))


@router.post("/reviews/{claim_id}/match")
def match(claim_id: UUID, body: Match, key: Key, authorization: Authorization = None):
    def write(db, actor):
        versioned(db, claim_id, body)
        ref = matching.ClaimRef(claim_id, body.revision)
        target = body.incident.ref() if body.incident else None
        args = {"reviewer": str(actor["actor_id"]), "reason": body.reason}
        if body.action == "retract":
            if not target:
                raise ValueError("incident_required")
            result = matching.retract_claim(db, ref, target, **args)
            return {"decision_id": result[0], "incident_id": result[1].incident_id, "revision": result[1].revision}
        result, incident = matching.review_match(db, ref, body.action, incident=target,
                                                  expected_decision=body.expected_decision, **args)
        return {"decision_id": result, "incident_id": incident.incident_id if incident else None,
                "revision": incident.revision if incident else None}
    return execute(authorization, "reviewer", "match", entity=claim_id, body=body, key=key, work=write)


@router.post("/reviews/{claim_id}/lineage")
def lineage(claim_id: UUID, body: Lineage, key: Key, authorization: Authorization = None):
    def write(db, actor):
        versioned(db, claim_id, body)
        result = matching.review_lineage(db, matching.ClaimRef(claim_id, body.revision), body.span_id,
                                        origin_id=body.origin_id, dependency=body.dependency, expected_review=body.expected_review,
                                        reviewer=str(actor["actor_id"]), reason=body.reason)
        return {"lineage_id": result}
    return execute(authorization, "reviewer", "lineage", entity=claim_id, body=body, key=key, work=write)


@router.post("/reviews/{claim_id}/assessment")
def assessment(claim_id: UUID, body: Assessment, key: Key, authorization: Authorization = None):
    def write(db, actor):
        versioned(db, claim_id, body)
        result, _ = matching.assess_incident(db, body.incident.ref(), matching.ClaimRef(claim_id, body.revision),
                                             reviewer=str(actor["actor_id"]), reason=body.reason)
        return {"assessment_id": result}
    return execute(authorization, "reviewer", "assessment", entity=claim_id, body=body, key=key, work=write)


@router.post("/incidents/{incident_id}/merge-or-split")
def topology(incident_id: UUID, body: Topology, key: Key, authorization: Authorization = None):
    def write(db, actor):
        source = matching.IncidentRef(incident_id, body.revision)
        args = {"reviewer": str(actor["actor_id"]), "reason": body.reason}
        incident_ids = [incident_id] + ([body.target.incident_id] if body.target else [])
        stale = db.execute("""
            SELECT 1 FROM evidence.incident_claims m JOIN evidence.latest_claim_revisions c USING (claim_id)
            WHERE m.incident_id=ANY(%s) AND m.closed_by IS NULL AND m.claim_revision<>c.revision LIMIT 1
            """, (incident_ids,)).fetchone()
        if stale:
            raise matching.ReviewConflict("incident_membership_changed")
        if body.action == "merge" and body.target and not body.claims and not body.anchor:
            result, first, second = matching.merge_incidents(db, source, body.target.ref(), **args)
        elif body.action == "split" and body.claims and body.anchor and not body.target:
            result, first, second = matching.split_incident(db, source, [c.ref() for c in body.claims],
                                                           anchor=body.anchor.ref(), **args)
        else:
            raise ValueError("invalid_topology")
        return {"decision_id": result, "incidents": [first._asdict(), second._asdict()]}
    return execute(authorization, "reviewer", "topology", entity=incident_id, body=body, key=key, work=write)


@router.post("/incidents/{incident_id}/attribution")
def attribution(incident_id: UUID, body: Attribution, key: Key, authorization: Authorization = None):
    def write(db, actor):
        result = matching.review_attribution(db, matching.IncidentRef(incident_id, body.revision),
            actor_label=body.actor_label, proposition=body.proposition, status=body.status,
            links=body.links, reviewer=str(actor["actor_id"]), reason=body.reason, expected_review=body.expected_review)
        return {"attribution_id": result}
    return execute(authorization, "reviewer", "attribution", entity=incident_id, body=body, key=key, work=write)


@router.post("/reviews/{claim_id}/flags")
def flag(claim_id: UUID, body: Flag, key: Key, authorization: Authorization = None):
    def write(db, actor):
        versioned(db, claim_id, body)
        if body.resolve:
            result = db.execute("""
                UPDATE evidence.review_flags SET resolved_at=clock_timestamp()
                WHERE flag_id=%s AND claim_id=%s AND kind=%s AND resolved_at IS NULL RETURNING flag_id
                """, (body.resolve, claim_id, body.kind)).fetchone()
            if not result:
                raise matching.ReviewConflict("flag_changed")
        else:
            result = db.execute("""
                INSERT INTO evidence.review_flags (claim_id,claim_revision,kind) VALUES (%s,%s,%s) RETURNING flag_id
                """, (claim_id, body.revision, body.kind)).fetchone()
        return result
    return execute(authorization, "reviewer", "flag", entity=claim_id, body=body, key=key, work=write)


@router.post("/review-policy")
def policy(body: Policy, key: Key, authorization: Authorization = None):
    def write(db, actor):
        current = db.execute("SELECT generation FROM evidence.review_policy").fetchone()
        if (current["generation"] if current else None) != body.expected_generation:
            raise matching.ReviewConflict("policy_changed")
        approved = db.execute("""
            SELECT 1 FROM evidence.policy_versions WHERE version=%s AND approved_at IS NOT NULL AND effective_on<=current_date
            """, (body.version,)).fetchone()
        if not approved:
            raise ValueError("policy_not_approved")
        result = db.execute("""
            INSERT INTO evidence.review_policy (version) VALUES (%s)
            ON CONFLICT (singleton) DO UPDATE SET version=excluded.version
            RETURNING version,generation
            """, (body.version,)).fetchone()
        publication.set_methodology(db, body.version)
        return result
    return execute(authorization, "administrator", "policy", body=body, key=key, work=write)


@router.post("/review-access")
def access(body: Access, key: Key, authorization: Authorization = None):
    def write(db, actor):
        current = db.execute("SELECT grant_version FROM evidence.review_principals WHERE subject=%s",
                             (body.subject,)).fetchone()
        if (current["grant_version"] if current else None) != body.expected_grant:
            raise matching.ReviewConflict("grant_changed")
        if body.expires_at.tzinfo is None:
            raise ValueError("timezone_required")
        return db.execute("""
            INSERT INTO evidence.review_principals (subject,roles,expires_at) VALUES (%s,%s,%s)
            ON CONFLICT (subject) DO UPDATE SET roles=excluded.roles,expires_at=excluded.expires_at
            RETURNING actor_id,grant_version
            """, (body.subject, sorted(set(body.roles)), body.expires_at)).fetchone()
    return execute(authorization, "administrator", "access", body=body, key=key, work=write)


PublicID = Annotated[str, Field(pattern=r"^r_[a-z0-9]{16}$")]


class CorrectionDecision(Action):
    action: Literal["acknowledge", "withhold", "close"]
    expected_revision: Revision | None = None
    disposition: Literal["duplicate", "no_change", "corrected", "withdrawn"] | None = None


@router.get("/corrections")
def correction_queue(urgent: bool, authorization: Authorization = None):
    def read(db, actor):
        return db.execute("""
            SELECT reference, public_id, received_at, acknowledged_at, withheld_revision
            FROM evidence.corrections WHERE urgent=%s AND closed_at IS NULL
            ORDER BY acknowledged_at IS NOT NULL, received_at, reference LIMIT 50
            """, (urgent,)).fetchall()
    return execute(authorization, "moderator", "correction_queue", work=read)


@router.get("/corrections/{reference}")
def correction_detail(reference: UUID, authorization: Authorization = None):
    def read(db, actor):
        row = db.execute("""
            SELECT reference, public_id, urgent, received_at, acknowledged_at, withheld_revision, closed_at, disposition,
                CASE WHEN received_at > clock_timestamp()-interval '7 days' THEN description END AS description
            FROM evidence.corrections WHERE reference=%s
            """, (reference,)).fetchone()
        if row is None:
            raise HTTPException(404, "correction_not_found")
        return row
    return execute(authorization, "moderator", "correction_read", entity=reference, work=read)


@router.post("/corrections/{reference}")
def moderate_correction(reference: UUID, body: CorrectionDecision, key: Key, authorization: Authorization = None):
    def write(db, actor):
        if (body.expected_revision is not None) != (body.action == "withhold") or (
            body.disposition is not None
        ) != (body.action == "close"):
            raise ValueError("invalid_correction_decision")
        row = db.execute("""
            SELECT public_id, withheld_revision, closed_at FROM evidence.corrections WHERE reference=%s FOR UPDATE
            """, (reference,)).fetchone()
        if row is None:
            raise HTTPException(404, "correction_not_found")
        if row["closed_at"] or (body.action == "withhold" and row["withheld_revision"] is not None):
            raise HTTPException(409, "correction_state_changed")
        if body.action == "withhold":
            result = publication.withdraw(db, row["public_id"], body.expected_revision)
            db.execute("""
                UPDATE reader.records SET correction_review_required=true, review_after=clock_timestamp()
                WHERE public_id=%s
                """, (row["public_id"],))
            db.execute("""
                INSERT INTO evidence.review_flags (claim_id,claim_revision,kind)
                SELECT c.claim_id,c.revision,'correction'
                FROM evidence.publication_dependencies d JOIN evidence.latest_claim_revisions c
                ON d.reference=c.claim_id::text AND d.kind='claim' WHERE d.public_id=%s
                """, (row["public_id"],))
            db.execute("UPDATE evidence.corrections SET withheld_revision=%s WHERE reference=%s",
                       (result["revision"], reference))
        elif body.action == "close":
            db.execute("""
                UPDATE evidence.corrections SET closed_at=clock_timestamp(), disposition=%s, description=NULL
                WHERE reference=%s
                """, (body.disposition, reference))
        db.execute("""
            UPDATE evidence.corrections SET acknowledged_at=COALESCE(acknowledged_at,clock_timestamp())
            WHERE reference=%s
            """, (reference,))
        return {"reference": reference, "public_id": row["public_id"], "state": body.action,
                "disposition": body.disposition}
    return execute(authorization, "moderator", "correction", entity=reference, body=body, key=key, work=write)


class Publish(Versioned):
    claim_id: UUID
    publication_hash: Hash
    expected_revision: Revision | None


class Withdraw(Action):
    expected_revision: Revision


class PublicationPause(Action):
    paused: bool
    expected_generation: UUID


@router.get("/publications/preview/{claim_id}")
def publication_preview(claim_id: UUID, authorization: Authorization = None):
    def read(db, actor):
        current = store.candidate(db, claim_id)
        publication_detail, _ = publication.inspect(db, current)
        return {"claim_id": claim_id, "revision": current["claim"]["revision"],
                "input_hash": current["input_hash"], "preview_hash": current["preview_hash"],
                "publication_detail": publication_detail}
    return execute(authorization, "publisher", "publication_preview", work=read)


@router.post("/publications")
def publish(body: Publish, key: Key, authorization: Authorization = None):
    return execute(authorization, "publisher", "publish", entity=body.claim_id, body=body,
                   key=key, work=lambda db, actor: publication.publish(db, body, actor))


@router.post("/publications/{public_id}/withdraw")
def withdraw(public_id: PublicID, body: Withdraw, key: Key, authorization: Authorization = None):
    return execute(authorization, "publisher|administrator", "withdraw", body=body, key=key,
                   work=lambda db, actor: publication.withdraw(db, public_id, body.expected_revision),
                   # The public ID is included in the receipt's request binding.
                   entity=public_id)


@router.get("/publication-control")
def publication_control(authorization: Authorization = None):
    return execute(authorization, "administrator", "publication_control", work=lambda db, actor:
                   db.execute("SELECT paused,generation FROM evidence.publication_control").fetchone())


@router.post("/publication-control")
def publication_pause(body: PublicationPause, key: Key, authorization: Authorization = None):
    def write(db, actor):
        row = db.execute("""
            UPDATE evidence.publication_control SET paused=%s,generation=gen_random_uuid()
            WHERE generation=%s RETURNING paused,generation
            """, (body.paused, body.expected_generation)).fetchone()
        if not row:
            raise matching.ReviewConflict("publication_control_changed")
        return row
    return execute(authorization, "administrator", "publication_pause", body=body, key=key, work=write)
