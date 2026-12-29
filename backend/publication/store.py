"""Publication gate and immutable public snapshots."""

import re
from datetime import datetime, timedelta
from secrets import token_hex

from psycopg.types.json import Jsonb

from contracts.generate_reader import SCHEMAS, verify, verify_period, verify_quantity

from backend.matching.store import ReviewConflict
from backend.reporting_window import ReportingWindow
from backend.review import store


def methodology(version, window=None):
    return {
        "version": version,
        "coverage": window.coverage() if window else "Coverage is limited to explicitly reviewed and published records.",
        "inclusion": "Published accounts require current evidence, editorial review and publication approval.",
        "independence": "Support reflects reviewed evidence origins; repeated reports are not independent corroboration.",
        "limitations": "Reported quantities may be incomplete, uncertain or disputed. They are not cumulative totals.",
        "updates": "Corrections require renewed review. Withdrawn records are withheld from public access.",
    }


def set_methodology(db, version):
    row = db.execute("SELECT rules FROM evidence.policy_versions WHERE version=%s", (version,)).fetchone()
    rules = row["rules"] if row else {}
    config = rules.get("publication")
    if (isinstance(config, dict) and config.get("enabled") is True
            and re.fullmatch(r"[a-zA-Z0-9_.-]{1,40}", version)):
        window = None
        if "reporting_window" in rules:
            try:
                window = ReportingWindow.parse(rules["reporting_window"])
            except ValueError:
                return
            if not window.enabled:
                return
        db.execute("""
            INSERT INTO reader.methodology(payload) VALUES (%s)
            ON CONFLICT(singleton) DO UPDATE SET payload=excluded.payload
            """, (Jsonb(methodology(version, window)),))


def inspect(db, current):
    claim = current["claim"]
    incident = current["refs"]["incident"]
    kind, subject = ("incident", incident["incident_id"]) if incident else ("claim", claim["claim_id"])
    control = db.execute("SELECT paused,generation FROM evidence.publication_control").fetchone()
    existing = db.execute("""
        SELECT r.public_id,r.revision,r.review_after,r.correction_review_required,
            r.withdrawn OR r.valid_until<=clock_timestamp() AS withdrawn,
            EXISTS (SELECT 1 FROM evidence.corrections c WHERE c.public_id=r.public_id
                    AND c.withheld_revision IS NOT NULL AND c.closed_at IS NULL) AS correction_open
        FROM evidence.publication_subjects s JOIN reader.records r USING(public_id)
        WHERE s.subject_kind=%s AND s.subject_id=%s
        """, (kind, subject)).fetchone()
    result = {
        "public_id": existing["public_id"] if existing else None,
        "revision": existing["revision"] if existing else None,
        "state": ("withdrawn" if existing["withdrawn"] else "published") if existing else "unpublished",
        "paused": control["paused"], "blockers": [], "preview": None, "hash": None,
    }
    ids = {claim["claim_id"], *(m["claim_id"] for m in current["refs"]["members"])}
    if len(ids) > 24:
        result["blockers"].append("publication_members_limit")
        return result, None
    candidates = [current if cid == claim["claim_id"] else store.candidate(db, cid) for cid in sorted(ids)]
    approvals = [store.approval_status(db, c) for c in candidates]
    blockers = result["blockers"]
    if control["paused"]:
        blockers.append("publication_paused")
    if result["state"] == "published":
        blockers.append("already_published")
    if existing and existing["correction_open"]:
        blockers.append("correction_pending")
    for c, approval in zip(candidates, approvals):
        blockers.extend(c["blockers"])
        if c["publication_blocker"]:
            blockers.append(c["publication_blocker"])
        if not approval["eligible"]:
            blockers.append("current_approval_required")
        if existing and existing["correction_review_required"] and not approval["secondary"]:
            blockers.append("correction_second_review_required")
    version = current["refs"]["policy"]["version"]
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,40}", version):
        blockers.append("public_policy_version_invalid")
    result["blockers"] = sorted(set(blockers))
    if any(c["preview"]["public_account"] is None for c in candidates):
        return result, None
    accounts, citations, attributions, dependencies, expiries, periods = [], {}, {}, set(), [], []
    regions = set()
    for c, approval in zip(candidates, approvals):
        projected = c["preview"]["public_account"]
        refs = c["refs"]
        account = dict(projected["account"])
        regions.add(projected["region"])
        periods.append(projected["event_period"])
        decisions = db.execute("""
            SELECT d.actor_id,d.reviewed_at,p.expires_at FROM evidence.review_decisions d
            JOIN evidence.review_principals p USING(actor_id) WHERE d.decision_id=ANY(%s::uuid[])
            """, ([v for v in (approval["primary"], approval["secondary"]) if v],)).fetchall()
        account["reviewed_on"] = max((d["reviewed_at"].date().isoformat() for d in decisions), default=None)
        if existing and existing["review_after"] is not None and any(
            d["reviewed_at"] <= existing["review_after"] for d in decisions
        ):
            result["blockers"].append("renewed_approval_required")
        for d in decisions:
            dependencies.add(("principal", str(d["actor_id"])))
            expiries.append(d["expires_at"])
        accounts.append(account)
        citations.update((x["id"], x) for x in projected["citations"])
        attributions.update((store.digest(x), x) for x in projected["attributions"])
        dependencies.add(("claim", c["claim"]["claim_id"]))
        if refs["incident"]:
            dependencies.add(("incident", refs["incident"]["incident_id"]))
            if refs["incident"]["place_key"]:
                dependencies.add(("place", refs["incident"]["place_key"]))
        dependencies.update(("attribution", str(x)) for x in refs["attribution_ids"])
        for e in refs["evidence"]:
            dependencies.update((k, str(e[col])) for k, col in (
                ("document", "document_id"), ("source", "source_id"), ("version", "version_id")))
            if e["eligible"]:
                expiries.append(datetime.fromisoformat(e["screened_at"]) + timedelta(days=e["retention_days"]))
                if e.get("permission_expires_at"):
                    expiries.append(datetime.fromisoformat(e["permission_expires_at"]))
    if len(regions) > 1:
        result["blockers"].append("public_region_conflict")
    when = periods[0] if all(p == periods[0] for p in periods) else {"precision": "unknown", "start": None, "end": None}
    region = next(iter(regions)) if len(regions) == 1 else None
    preview = {
        "summary": {
            "title": "Reviewed civilian harm accounts", "region": region, "event_period": when,
            "harm_types": sorted({a["harm_type"] for a in accounts}),
            "support_labels": sorted({a["support"] for a in accounts}),
            "contention_labels": sorted({a["contention"] for a in accounts}),
        },
        "methodology_version": version,
        "description": "These accounts preserve reviewed source estimates and uncertainty. No combined count is inferred.",
        "accounts": accounts, "attributions": list(attributions.values()), "citations": list(citations.values()),
    }
    result["preview"] = preview
    corrected = bool(existing and existing["correction_review_required"])
    result["hash"] = store.digest({
        "preview": preview, "revision": result["revision"], "public_id": result["public_id"],
        "corrected": corrected,
        "inputs": [(c["input_hash"], c["preview_hash"], a["latest_decision"]) for c, a in zip(candidates, approvals)],
    })
    result["blockers"] = sorted(set(result["blockers"]))
    return result, (kind, subject, dependencies, min(expiries) if expiries else None, corrected)


def publish(db, body, actor):
    # Change the row version so an export with an older snapshot fails to lock the fence.
    db.execute("UPDATE evidence.publication_control SET generation=generation")
    current = store.candidate(db, body.claim_id)
    store.check_version(current, body.revision, body.input_hash, body.preview_hash)
    result, binding = inspect(db, current)
    if result["blockers"] or binding is None:
        raise ReviewConflict("publication_blocked")
    if result["hash"] != body.publication_hash or result["revision"] != body.expected_revision:
        raise ReviewConflict("publication_inputs_changed")
    kind, subject, dependencies, expires, corrected = binding
    now = db.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
    if expires is None or expires <= now or actor["expires_at"] <= now:
        raise ReviewConflict("publication_expired")
    public_id = result["public_id"] or "r_" + token_hex(8)
    revision = (result["revision"] or 0) + 1
    history = db.execute("""
        SELECT payload->'history' AS history FROM reader.snapshots WHERE public_id=%s AND revision=%s
        """, (public_id, revision-1)).fetchone()
    preview = result["preview"]
    note = "Reviewed publication" if revision == 1 else (
        "Record reviewed after a correction request" if corrected
        else "Reviewed updated revision")
    payload = {**preview, "summary": {**preview["summary"], "id": public_id}, "revision": revision,
               "history": [*(history["history"][-19:] if history else []),
                           {"revision": revision, "published_on": now.date().isoformat(),
                            "note": note}]}
    verify(SCHEMAS["IncidentDetail"], payload, "publication")
    verify_period(payload["summary"]["event_period"])
    for account in payload["accounts"]:
        verify_period(account["reporting_period"])
        verify_quantity(account["reported"])
    db.execute("""
        INSERT INTO reader.records(public_id,revision,valid_until) VALUES (%s,%s,%s)
        ON CONFLICT (public_id) DO UPDATE SET revision=excluded.revision,valid_until=excluded.valid_until,
            withdrawn=false,review_after=NULL,correction_review_required=false
        """, (public_id, revision, expires))
    if not result["public_id"]:
        db.execute("INSERT INTO evidence.publication_subjects VALUES (%s,%s,%s)", (kind, subject, public_id))
    db.execute("INSERT INTO reader.snapshots VALUES (%s,%s,%s)", (public_id, revision, Jsonb(payload)))
    db.execute("DELETE FROM evidence.publication_dependencies WHERE public_id=%s", (public_id,))
    with db.cursor() as cur:
        cur.executemany("INSERT INTO evidence.publication_dependencies VALUES (%s,%s,%s)",
                        [(public_id, k, ref) for k, ref in sorted(dependencies)])
    db.execute("INSERT INTO evidence.publication_outbox(public_id,revision,action) VALUES (%s,%s,'publish')",
               (public_id, revision))
    set_methodology(db, preview["methodology_version"])
    return {"public_id": public_id, "revision": revision, "state": "published"}


def withdraw(db, public_id, expected_revision):
    db.execute("UPDATE evidence.publication_control SET generation=generation")
    row = db.execute("SELECT revision,withdrawn FROM reader.records WHERE public_id=%s FOR UPDATE", (public_id,)).fetchone()
    if row is None or row["revision"] != expected_revision:
        raise ReviewConflict("publication_inputs_changed")
    if not row["withdrawn"]:
        db.execute("UPDATE reader.records SET withdrawn=true, review_after=clock_timestamp() WHERE public_id=%s", (public_id,))
        db.execute("INSERT INTO evidence.publication_outbox(public_id,revision,action) VALUES (%s,%s,'withdraw')",
                   (public_id, expected_revision))
    return {"public_id": public_id, "revision": expected_revision, "state": "withdrawn"}
