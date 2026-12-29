"""Transactional review state, candidate bindings and receipt storage."""

import json
from hashlib import sha256
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb

from backend.matching.store import ReviewConflict
from backend.publication.projection import project_claim


def json_value(value):
    return json.loads(json.dumps(value, default=str, allow_nan=False))


def digest(value):
    return sha256(json.dumps(json_value(value), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def audit(db, actor, role, action, reason, entity=None, before=None, after=None):
    db.execute("""
        INSERT INTO evidence.review_audit
            (actor_id, role, action, reason, entity_id, before_ref, after_ref)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        """, (actor, role, action, reason, entity, Jsonb(json_value(before)), Jsonb(json_value(after))))


def candidate(db, claim_id):
    claim_id = UUID(str(claim_id))
    claim = db.execute("SELECT * FROM evidence.latest_claim_revisions WHERE claim_id = %s", (claim_id,)).fetchone()
    if not claim:
        raise ReviewConflict("claim_not_found")
    policy = db.execute("""
        SELECT r.version,r.generation,p.rules FROM evidence.review_policy r JOIN evidence.policy_versions p USING (version)
        WHERE p.approved_at IS NOT NULL AND p.effective_on<=current_date
        """).fetchone()
    if not policy:
        raise ReviewConflict("review_policy_unconfigured")
    rules = policy.pop("rules")
    incident = db.execute("""
        SELECT i.incident_id, i.revision, m.claim_revision, i.place_key, p.label AS place
        FROM evidence.incident_claims m JOIN evidence.incidents i USING (incident_id)
        LEFT JOIN evidence.coarse_places p USING (place_key)
        WHERE m.claim_id = %s AND m.closed_by IS NULL AND i.merged_into IS NULL
        """, (claim_id,)).fetchone()
    members = db.execute("""
        SELECT m.claim_id, m.claim_revision, c.revision AS latest_revision
        FROM evidence.incident_claims m JOIN evidence.latest_claim_revisions c USING (claim_id)
        WHERE m.incident_id = %s AND m.closed_by IS NULL ORDER BY m.claim_id
        """, (incident["incident_id"],)).fetchall() if incident else []
    ids = sorted({claim_id, *(m["claim_id"] for m in members)})
    evidence = db.execute("""
        SELECT e.*,v.published_on,
            CASE WHEN p.rules ? 'reporting_window' THEN jsonb_build_object(
                'config', p.rules->'reporting_window',
                'approved', p.approved_at IS NOT NULL AND p.effective_on <= current_date
            ) END AS reporting_window_policy
        FROM evidence.review_evidence e JOIN evidence.document_versions v USING (version_id)
        JOIN evidence.policy_versions p ON p.version = e.source_policy
        JOIN evidence.latest_claim_revisions c
          ON (e.claim_id,e.claim_revision) = (c.claim_id,c.revision)
        WHERE e.claim_id = ANY(%s) ORDER BY e.claim_id, e.span_id
        """, (ids,)).fetchall()
    for link in evidence:
        if link["permission_expires_at"] is None:
            link.pop("permission_expires_at")
        if link["reporting_window_policy"] is None:
            link.pop("reporting_window_policy")
    models = db.execute("""
        SELECT DISTINCT ON (c.claim_id) c.claim_id,c.revision,r.job_id,r.extractor_version,r.prompt_version,r.schema_version,r.mode
        FROM evidence.extraction_candidates c JOIN evidence.extraction_runs r USING (job_id)
        WHERE c.claim_id = ANY(%s) ORDER BY c.claim_id,c.revision DESC,r.job_id DESC,c.span_id,c.part
        """, (ids,)).fetchall()
    flags = db.execute("""
        SELECT flag_id, claim_id,claim_revision,kind,resolved_at FROM evidence.review_flags
        WHERE claim_id = ANY(%s) ORDER BY flag_id
        """, (ids,)).fetchall()
    matches = db.execute("""
        SELECT DISTINCT ON (claim_id) claim_id,claim_revision,decision_id,action
        FROM evidence.match_decisions WHERE claim_id = ANY(%s) ORDER BY claim_id,decision_id DESC
        """, (ids,)).fetchall()
    assessments = []
    attributions = []
    attribution_links = []
    if incident:
        assessments = db.execute("""
            SELECT assessment_id,claim_id,claim_revision,result FROM evidence.current_incident_assessments
            WHERE incident_id = %s ORDER BY claim_id
            """, (incident["incident_id"],)).fetchall()
        attributions = db.execute("""
            SELECT attribution_id,actor_label,proposition,status FROM evidence.current_attribution_reviews
            WHERE incident_id = %s ORDER BY attribution_id
            """, (incident["incident_id"],)).fetchall()
        attribution_links = db.execute("""
            SELECT attribution_id,span_id,origin_id,relationship FROM evidence.attribution_evidence
            WHERE attribution_id = ANY(%s) ORDER BY attribution_id,span_id
            """, ([a["attribution_id"] for a in attributions],)).fetchall()
    refs = {
        "claim_id": claim_id, "claim_revision": claim["revision"], "policy": policy,
        "incident": incident, "members": members, "evidence": evidence, "models": models,
        "flags": flags, "matches": matches, "assessment_ids": [a["assessment_id"] for a in assessments],
        "attribution_ids": [a["attribution_id"] for a in attributions], "attribution_links": attribution_links,
    }
    # This is the claim-level candidate contract consumed by the publication gate.
    preview = {key: claim[key] for key in (
        "harm_type", "population", "scope", "value_kind", "unit", "lower_bound", "upper_bound",
        "approximate_value", "comparator", "event_start", "event_end", "event_date_precision",
        "period_start", "period_end", "qualifier", "population_detail", "scope_detail",
    )}
    preview["place"] = incident["place"] if incident else None
    assessment = next((a for a in assessments if a["claim_id"] == claim_id), None)
    preview["support"] = assessment["result"]["support"] if assessment else "unassessed"
    preview["contention"] = assessment["result"]["contention"] if assessment else "unassessed"
    preview["attribution"] = [{k: a[k] for k in ("actor_label", "proposition", "status")} for a in attributions]
    public, public_blocker = project_claim(claim, preview, evidence, rules, attributions, attribution_links)
    preview["public_account"] = public
    blockers = []
    if not evidence or any(not e["eligible"] for e in evidence) or any(
        not any(e["claim_id"] == member and e["relationship"] == "supports" for e in evidence) for member in ids
    ):
        blockers.append("evidence_unavailable")
    if any(f["resolved_at"] is None for f in flags):
        blockers.append("open_review_flag")
    if any(m["claim_revision"] != m["latest_revision"] for m in members):
        blockers.append("incident_membership_changed")
    if any(m["action"] == "retract" for m in matches):
        blockers.append("retracted_claim")
    if claim["scope"] == "incident" and not assessment:
        blockers.append("assessment_required")
    if any(link["span_id"] not in {e["span_id"] for e in evidence} for link in attribution_links):
        blockers.append("attribution_evidence_unavailable")
    if claim["scope"] not in ("incident", "aggregate") or claim["population"] != "civilian":
        blockers.append("scope_not_publishable")
    secondary = bool(claim["revision"] > 1 or flags or attributions or preview["contention"] == "disputed"
                     or db.execute("""
        SELECT 1 FROM evidence.review_decisions WHERE claim_id=%s AND claim_revision=%s AND action='request_second'
        LIMIT 1
        """, (claim_id, claim["revision"])).fetchone())
    return json_value({
        "claim": claim, "refs": refs, "preview": preview, "input_hash": digest(refs),
        "preview_hash": digest(preview), "blockers": blockers, "requires_second": secondary,
        "lifecycle": "retracted" if "retracted_claim" in blockers else "attached" if incident else "unassigned",
        "publication": "unpublished", "publication_blocker": public_blocker,
    })


def approval_status(db, candidate):
    """Recompute candidate in the caller's publication transaction before using this gate."""
    claim = candidate["claim"]
    rows = db.execute("""
        SELECT d.*, p.roles, p.expires_at > clock_timestamp() AS active,
               p.grant_version = d.grant_version AS current_grant
        FROM evidence.review_decisions d JOIN evidence.review_principals p USING (actor_id)
        WHERE d.claim_id = %s ORDER BY d.sequence DESC LIMIT 2
        """, (claim["claim_id"],)).fetchall()
    primary = rows[1] if len(rows) == 2 and rows[0]["action"] == "second_approve" else (rows[0] if rows else None)
    second = rows[0] if primary and rows[0]["action"] == "second_approve" else None

    def valid(row, action):
        return bool(row and row["action"] == action and row["active"] and row["current_grant"]
                    and "reviewer" in row["roles"] and row["input_hash"] == candidate["input_hash"]
                    and row["preview_hash"] == candidate["preview_hash"])

    first_ok = valid(primary, "approve")
    second_ok = first_ok and valid(second, "second_approve") and primary["actor_id"] != second["actor_id"]
    approved = first_ok and (second_ok or not candidate["requires_second"])
    state = "needs_review"
    if approved:
        state = "approved"
    elif first_ok:
        state = "awaiting_second"
    elif rows and rows[0]["input_hash"] == candidate["input_hash"] and rows[0]["action"] in (
        "hold", "reject", "request_second"
    ):
        state = rows[0]["action"]
    return json_value({
        "state": state,
        "primary": primary["decision_id"] if first_ok else None,
        "secondary": second["decision_id"] if second_ok else None,
        "primary_actor": primary["actor_id"] if first_ok else None,
        "latest_decision": rows[0]["decision_id"] if rows else None,
        "next_action": rows[0]["next_action"] if rows and state in ("hold", "request_second") else None,
        "eligible": bool(approved and not candidate["blockers"]),
    })


def check_version(current, revision, input_hash, preview_hash):
    if (current["claim"]["revision"] != revision or current["input_hash"] != input_hash
            or current["preview_hash"] != preview_hash):
        raise ReviewConflict("review_inputs_changed")


def decide(db, current, actor, action, reason, expected_decision, next_action):
    if action == "request_second":
        next_action = "second_review"
    if (action in ("hold", "request_second")) != (next_action is not None):
        raise ValueError("invalid_next_action")
    status = approval_status(db, current)
    if status["latest_decision"] != (str(expected_decision) if expected_decision else None):
        raise ReviewConflict("review_decision_changed")
    if action in ("approve", "second_approve") and current["blockers"]:
        raise ReviewConflict("review_blocked")
    if action == "second_approve" and (status["state"] != "awaiting_second"
                                       or status["primary_actor"] == str(actor["actor_id"])):
        raise ReviewConflict("distinct_second_reviewer_required")
    if action == "approve" and status["primary"]:
        raise ReviewConflict("already_approved")
    policy = current["refs"]["policy"]
    decision = db.execute("""
        INSERT INTO evidence.review_decisions (
            claim_id,claim_revision,actor_id,grant_version,action,input_hash,preview_hash,
            policy_version,policy_generation,input_refs,reason,next_action
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING decision_id
        """, (current["claim"]["claim_id"], current["claim"]["revision"], actor["actor_id"],
              actor["grant_version"], action, current["input_hash"], current["preview_hash"], policy["version"],
              policy["generation"], Jsonb(current["refs"]), reason, next_action)).fetchone()
    return {"decision_id": str(decision["decision_id"]), "review": approval_status(db, candidate(db, current["claim"]["claim_id"]))}


def edit(db, current, changes, evidence):
    claim = current["claim"].copy()
    claim.pop("previous_revision")
    claim.update(changes)
    claim["revision"] += 1
    claim["policy_version"] = current["refs"]["policy"]["version"]
    db.execute(sql.SQL("INSERT INTO evidence.claim_revisions ({}) VALUES ({})").format(
        sql.SQL(",").join(map(sql.Identifier, claim)), sql.SQL(",").join(sql.Placeholder() for _ in claim)
    ), tuple(claim.values()))
    if evidence is None:
        db.execute("""
            INSERT INTO evidence.claim_evidence
            SELECT claim_id,%s,span_id,relationship FROM evidence.claim_evidence
            WHERE claim_id=%s AND claim_revision=%s
            """, (claim["revision"], claim["claim_id"], claim["revision"] - 1))
    else:
        if not any(relationship == "supports" for _, relationship in evidence):
            raise ValueError("supporting_evidence_required")
        for span, relationship in evidence:
            db.execute("""
                INSERT INTO evidence.claim_evidence VALUES (%s,%s,%s,%s)
                """, (claim["claim_id"], claim["revision"], span, relationship))
    return {"claim_id": claim["claim_id"], "revision": claim["revision"]}
