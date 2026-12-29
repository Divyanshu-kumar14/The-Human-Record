"""Opt-in citation checks bound to an approved source and exact captured report."""

from hashlib import sha256

import psycopg
from psycopg.rows import dict_row

from .documents import PERMITTED_TYPES, extract_document
from .feed import Candidate, IngestionError, approved_url, fetch_content
from .store import capture, enqueue, expire_permissions, load_source, mark_citation_unavailable, max_payload, pause_source, require_active


def register(db, source, reference):
    require_active(source)
    if (source["connector_type"] == "fixture" or not source["approved_by"] or not source["reviewed_at"]
            or not source["permission_reference"] or not source["permission_expires_at"]
            or source["retention_class"] != "internal"
            or not source["public_citation_allowed"] or not source["min_poll_interval_seconds"]
            or not source["max_bytes"] or not PERMITTED_TYPES.intersection(source["allowed_content_types"])):
        raise IngestionError("monitor_permission_required")
    document = db.execute("""
        SELECT d.document_id,d.original_reference,v.version_id
        FROM evidence.documents d JOIN evidence.document_versions v ON v.version_id=d.latest_version_id
        JOIN evidence.ingestion_observations o ON (o.version_id,o.generation)=(v.version_id,%s)
        JOIN evidence.policy_versions p ON p.version=v.policy_version
        JOIN evidence.document_version_content c ON c.version_id=v.version_id
        WHERE d.source_id=%s AND d.canonical_reference=%s AND v.parser_version IN ('plain-text-1','pdf-pdftotext-1')
            AND v.policy_version=%s AND p.approved_at IS NOT NULL AND p.effective_on<=current_date
            AND o.screening='screened' AND o.policy_version=v.policy_version
            AND o.screened_at > clock_timestamp() - make_interval(days => %s)
            AND c.normalized_text IS NOT NULL AND c.snapshot_reference IS NULL
        """, (source["ingestion_generation"], source["source_id"], reference,
              source["policy_version"], source["retention_days"])).fetchone()
    if not document:
        raise IngestionError("monitor_screened_report_required")
    url, _ = approved_url(document["original_reference"], source["approved_hosts"])
    if url != document["original_reference"] or "?" in url or len(url) > 512:
        raise IngestionError("monitor_url_disallowed")
    db.execute("""
        INSERT INTO evidence.citation_monitors (document_id,version_id,generation,url)
        VALUES (%s,%s,%s,%s)
        ON CONFLICT (document_id) DO UPDATE SET version_id=excluded.version_id,
            generation=excluded.generation,url=excluded.url,next_check_at=clock_timestamp(),
            checked_at=NULL,outcome='pending',token=gen_random_uuid()
        """, (document["document_id"], document["version_id"], source["ingestion_generation"], url))
    # An operator has explicitly attested that the exact report is again safe and citable.
    db.execute("""
        UPDATE evidence.documents SET citation_unavailable=false, ingestion_revision=ingestion_revision+1
        WHERE document_id=%s AND citation_unavailable
        """, (document["document_id"],))
    db.execute("""
        INSERT INTO evidence.review_audit(action,reason,entity_id,after_ref)
        VALUES ('citation_monitor_approved','source_change',%s,jsonb_build_object('version_id',%s::text,'generation',%s::bigint))
        """, (document["document_id"], document["version_id"], source["ingestion_generation"]))


def reserve(db):
    expire_permissions(db)
    watch = db.execute("""
        SELECT m.*,d.source_id,d.canonical_reference,v.content_sha256,v.published_on
        FROM evidence.citation_monitors m
        JOIN evidence.documents d USING(document_id)
        JOIN evidence.source_registry s USING(source_id)
        JOIN evidence.document_versions v ON v.version_id=m.version_id
        WHERE s.state='active' AND s.permission_expires_at > clock_timestamp()
            AND s.ingestion_generation=m.generation AND d.latest_version_id=m.version_id
            AND d.original_reference=m.url AND m.next_check_at <= clock_timestamp()
            AND s.next_poll_at <= clock_timestamp()
        ORDER BY m.next_check_at,m.document_id LIMIT 1 FOR UPDATE OF s,m SKIP LOCKED
        """).fetchone()
    if watch is None:
        return None
    source = load_source(db, watch["source_id"])
    # Reserve the same source-wide rate budget used by RSS polling.
    db.execute("""
        UPDATE evidence.source_registry SET next_poll_at=clock_timestamp()+make_interval(secs=>min_poll_interval_seconds)
        WHERE source_id=%s
        """, (source["source_id"],))
    watch["token"] = db.execute("""
        UPDATE evidence.citation_monitors SET token=gen_random_uuid(),
            next_check_at=clock_timestamp()+make_interval(secs=>greatest(%s, 60))
        WHERE document_id=%s RETURNING token
        """, (source["min_poll_interval_seconds"], watch["document_id"])).fetchone()["token"]
    return source, watch


def work_once(dsn):
    with psycopg.connect(dsn, row_factory=dict_row) as db:
        reserved = reserve(db)
    if reserved is None:
        return "idle"
    source, watch = reserved
    allowed = PERMITTED_TYPES.intersection(source["allowed_content_types"]) or {"text/plain"}
    parser_version = "plain-text-1"
    extracted = None
    try:
        body = fetch_content(watch["url"], source["approved_hosts"], allowed, max_payload(source))
        digest = sha256(body).digest()
        if digest == watch["content_sha256"]:
            outcome = "available"
        else:
            extracted, parser_version = extract_document(
                body, "application/pdf" if body.startswith(b"%PDF-") else "text/plain",
                max_bytes=max_payload(source),
            )
            outcome = "changed"
    except IngestionError as error:
        outcome = error.code

    with psycopg.connect(dsn, row_factory=dict_row) as db:
        source = load_source(db, watch["source_id"])
        current = db.execute("""
            SELECT 1 FROM evidence.citation_monitors m JOIN evidence.documents d USING(document_id)
            WHERE m.document_id=%s AND m.token=%s AND m.generation=%s
                AND d.latest_version_id=m.version_id AND d.original_reference=m.url FOR UPDATE OF m,d
            """, (watch["document_id"], watch["token"], source["ingestion_generation"])).fetchone()
        if source["state"] != "active" or not source["permission_valid"] or current is None:
            return "stale"
        db.execute("""
            UPDATE evidence.citation_monitors SET outcome=%s,checked_at=clock_timestamp() WHERE document_id=%s
            """, (outcome, watch["document_id"]))
        if outcome == "changed" and source["reporting_window"] is None and extracted is not None:
            candidate = Candidate(watch["canonical_reference"], extracted, digest, None, "en", parser_version)
            version, _, reason = capture(db, source, candidate)
            if reason is None:
                enqueue(db, "screen_version", source, f"screen:{version}:{source['ingestion_generation']}",
                        version, "screening_required")
        elif outcome != "available":
            mark_citation_unavailable(db, source, watch["canonical_reference"])
            if outcome == "source_access_denied":
                pause_source(db, source["source_id"], outcome)
        return outcome
