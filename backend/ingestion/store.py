import re
import unicodedata
from datetime import date
from hashlib import sha256

from backend.reporting_window import ReportingWindow
from .documents import PERMITTED_TYPES, extract_document
from .feed import MAX_BYTES, Candidate, IngestionError, approved_url, fetch_content

NORMALIZATION_VERSION = "plain-nfc-1"
SAFE_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
ALLOWED_LANGUAGES = frozenset({
    "en", "ar", "fr", "es", "uk", "ru", "my", "fa", "he", "so", "am", "ti", "sw", "pt", "de", "tr",
})
_LANG_TAG = re.compile(r"^([a-z]{2,3})(?:-[a-z0-9]{2,8})*$")


def load_source(db, source_id: str):
    source = db.execute("""
        SELECT s.*, (s.permission_expires_at IS NULL OR s.permission_expires_at > clock_timestamp()) AS permission_valid,
            p.rules ? 'reporting_window' AS window_scoped, p.rules->'reporting_window' AS window_config,
            (p.approved_at IS NOT NULL AND p.effective_on<=current_date) AS window_policy_approved
        FROM evidence.source_registry s JOIN evidence.policy_versions p ON p.version=s.policy_version
        WHERE s.source_id = %s FOR UPDATE OF s
        """, (source_id,)).fetchone()
    if source is None:
        raise IngestionError("source_unknown")
    source["reporting_window"] = None
    source["reporting_window_approved"] = not source.pop("window_scoped")
    config = source.pop("window_config")
    policy_approved = source.pop("window_policy_approved")
    if not source["reporting_window_approved"]:
        try:
            window = ReportingWindow.parse(config)
        except ValueError:
            return source
        source["reporting_window"] = window
        source["reporting_window_approved"] = policy_approved and window.enabled and source_id in window.source_ids
    return source


def require_active(source):
    if source["state"] != "active" or not source["permission_valid"]:
        raise IngestionError("source_inactive")
    if not source["reporting_window_approved"]:
        raise IngestionError("reporting_window_unapproved")


def pause_source(db, source_id, reason):
    if reason == "source_access_denied":
        db.execute("SELECT evidence.pause_source_access_denied(%s)", (source_id,))
        return
    db.execute("""
        UPDATE evidence.source_registry SET state='paused', pause_reason=%(reason)s,
            approved_by=CASE WHEN %(revoked)s THEN NULL ELSE approved_by END,
            reviewed_at=CASE WHEN %(revoked)s THEN NULL ELSE reviewed_at END,
            archive_allowed=archive_allowed AND NOT %(revoked)s,
            external_processing_allowed=external_processing_allowed AND NOT %(revoked)s,
            public_citation_allowed=public_citation_allowed AND NOT %(revoked)s
        WHERE source_id=%(source_id)s
        """, {"source_id": source_id, "reason": reason, "revoked": reason == "permission_revoked"})


def expire_permissions(db):
    row = db.execute("SELECT evidence.expire_source_permissions() AS affected").fetchone()
    return row["affected"] if isinstance(row, dict) else row[0]


def max_payload(source) -> int:
    return min(source["max_bytes"] or MAX_BYTES, MAX_BYTES)


def normalize(body: bytes, language: str) -> str:
    tag = (language or "").strip().lower()
    match = _LANG_TAG.fullmatch(tag)
    if not match or match.group(1) not in ALLOWED_LANGUAGES:
        raise IngestionError("unsupported_language")
    return normalize_text(body)


def normalize_text(body: bytes) -> str:
    try:
        text = body.decode("utf-8-sig")
    except UnicodeError:
        raise IngestionError("unsupported_text") from None
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not text:
        raise IngestionError("unsupported_text")
    # Reject all Cc/Cf control chars (including Unicode bidi override chars) except newline/tab.
    if (
        any(unicodedata.category(char) in ("Cc", "Cf") and char not in "\n\t" for char in text)
        or re.search(r"<\s*(?:/?[a-zA-Z]|[!?])", text)
        or "[SENSITIVE_LOCATION_TEST_MARKER]" in text
    ):
        raise IngestionError("unsafe_text")
    return text


def enqueue(db, kind, source, key, version_id=None, reason=None):
    db.execute("""
        INSERT INTO evidence.jobs (kind, source_id, generation, idempotency_key, version_id, reason)
        VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (idempotency_key) DO NOTHING
        """, (kind, source["source_id"], source["ingestion_generation"], key, version_id, reason))


def capture(db, source, candidate: Candidate):
    require_active(source)
    window = source["reporting_window"]
    if window is not None and (candidate.language != "en" or not window.contains(candidate.published_on)):
        raise IngestionError("reporting_window_outside_scope")
    if not SAFE_REFERENCE.fullmatch(candidate.reference):
        raise IngestionError("reference_disallowed")
    if len(candidate.body) > max_payload(source):
        raise IngestionError("body_too_large")
    try:
        text = normalize(candidate.body, candidate.language)
        reason = None
    except IngestionError as error:
        text, reason = None, error.code
    source_id = source["source_id"]
    document = db.execute("""
        INSERT INTO evidence.documents (source_id, canonical_reference, original_reference)
        VALUES (%s, %s, %s)
        ON CONFLICT (source_id, canonical_reference) DO NOTHING
        RETURNING document_id, latest_version_id, ingestion_revision
        """, (source_id, candidate.reference, candidate.reference)).fetchone()
    if document is None:
        document = db.execute("""
            SELECT document_id, latest_version_id, ingestion_revision FROM evidence.documents
            WHERE source_id = %s AND canonical_reference = %s FOR UPDATE
            """, (source_id, candidate.reference)).fetchone()
    document_id = document["document_id"]
    version = db.execute("""
        INSERT INTO evidence.document_versions (
            document_id, policy_version, content_sha256, normalized_sha256, normalized_length,
            normalization_version, parser_version, published_on, capture_status, language
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (document_id, content_sha256) DO NOTHING RETURNING version_id
        """, (document_id, source["policy_version"], candidate.digest,
              sha256(text.encode()).digest() if text is not None else None,
              len(text) if text is not None else None, NORMALIZATION_VERSION if text is not None else None,
              candidate.parser_version, candidate.published_on,
              "normalized" if reason is None else "quarantined",
              (candidate.language or "en").strip().lower() if _LANG_TAG.fullmatch((candidate.language or "").strip().lower()) else "en")).fetchone()
    if version is None:
        version = db.execute("""
            SELECT version_id, capture_status FROM evidence.document_versions
            WHERE document_id = %s AND content_sha256 = %s
            """, (document_id, candidate.digest)).fetchone()
        if version["capture_status"] != "normalized":
            reason = reason or "prior_capture_quarantined"
    version_id = version["version_id"]
    if version_id != document["latest_version_id"]:
        revision = document["ingestion_revision"] + 1
        db.execute("""
            UPDATE evidence.documents SET latest_version_id = %s, ingestion_revision = %s WHERE document_id = %s
            """, (version_id, revision, document_id))
        if document["latest_version_id"] is not None:
            enqueue(db, "review_document", source, f"changed:{document_id}:{revision}", version_id, "source_version_changed")

    generation = source["ingestion_generation"]
    archive_status = "prohibited"
    if source["archive_allowed"]:
        archive_status = "unsafe" if reason else "unavailable"
    db.execute("""
        INSERT INTO evidence.ingestion_observations (version_id, generation, policy_version, screening, reason, archive_status)
        VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (version_id, generation) DO NOTHING
        """, (version_id, generation, source["policy_version"],
              "blocked" if reason else "pending", reason, archive_status))
    return version_id, text, reason


def approve_text(db, source, version_id, body: bytes, language: str, citation: str | None = None):
    require_active(source)
    if source["reporting_window"] is not None and language != "en":
        raise IngestionError("reporting_window_outside_scope")
    if len(body) > max_payload(source):
        raise IngestionError("body_too_large")
    allow_extraction(db, source, version_id, normalize(body, language), citation)


def allow_extraction(db, source, version_id, text: str, citation: str | None):
    if source["retention_class"] != "internal" or not source["retention_days"]:
        raise IngestionError("retention_disallowed")
    if citation is not None:
        if not source["public_citation_allowed"]:
            raise IngestionError("citation_disallowed")
        citation, _ = approved_url(citation, source["approved_hosts"])
    generation = source["ingestion_generation"]
    observation = db.execute("""
        SELECT o.screening, v.normalized_sha256, v.normalization_version, v.document_id, v.published_on,
               (p.normalized_text IS NOT NULL AND o.screened_at > now() - make_interval(days => %s)) AS retained
        FROM evidence.ingestion_observations o
        JOIN evidence.document_versions v USING (version_id)
        JOIN evidence.documents d USING (document_id)
        LEFT JOIN evidence.document_version_content p USING (version_id)
        WHERE o.version_id = %s AND o.generation = %s AND d.source_id = %s AND d.latest_version_id = o.version_id
        """, (source["retention_days"], version_id, generation, source["source_id"])).fetchone()
    if observation is None or observation["screening"] == "blocked":
        raise IngestionError("screening_unavailable")
    window = source["reporting_window"]
    if window is not None and not window.contains(observation["published_on"]):
        raise IngestionError("reporting_window_outside_scope")
    if (observation["normalization_version"] != NORMALIZATION_VERSION
            or observation["normalized_sha256"] != sha256(text.encode()).digest()):
        raise IngestionError("review_text_mismatch")
    if citation is not None:
        db.execute("UPDATE evidence.documents SET original_reference = %s WHERE document_id = %s",
                   (citation, observation["document_id"]))
    if observation["screening"] == "screened":
        if not observation["retained"]:
            raise IngestionError("retention_expired")
        return
    inserted = db.execute("""
        INSERT INTO evidence.document_version_content (version_id, normalized_text)
        VALUES (%s, %s) ON CONFLICT (version_id) DO NOTHING
        """, (version_id, text))
    if inserted.rowcount == 0 and not db.execute("""
        SELECT 1 FROM evidence.document_version_content
        WHERE version_id = %s AND normalized_text = %s AND snapshot_reference IS NULL
        """, (version_id, text)).fetchone():
        raise IngestionError("retained_text_unavailable")
    db.execute("""
        UPDATE evidence.ingestion_observations SET screening = 'screened', screened_at = now()
        WHERE version_id = %s AND generation = %s
        """, (version_id, generation))
    db.execute("""
        UPDATE evidence.jobs SET state = 'done' WHERE kind = 'screen_version' AND version_id = %s
          AND generation = %s AND state = 'pending'
        """, (version_id, generation))
    enqueue(db, "extract_version", source, f"extract:{version_id}:{generation}", version_id)


def manual_import(db, source, reference: str, body: bytes, language: str,
                  published_on: date | None = None, citation: str | None = None,
                  content_type: str = "text/plain"):
    require_active(source)
    if source["connector_type"] not in ("manual", "fixture", "api") or content_type not in source["allowed_content_types"]:
        raise IngestionError("import_type_disallowed")
    extracted, parser_version = extract_document(body, content_type, max_bytes=max_payload(source))
    candidate = Candidate(reference, extracted, sha256(body).digest(), published_on, language, parser_version)
    version_id, text, reason = capture(db, source, candidate)
    if reason is None:
        allow_extraction(db, source, version_id, text, citation)
    return version_id, reason


def import_url(db, source, url: str, language: str = "en",
               published_on: date | None = None, content_type: str = "text/plain"):
    """Securely fetch an approved HTTPS document URL with SSRF pinning and queue it for screening."""
    require_active(source)
    if content_type not in PERMITTED_TYPES or content_type not in source["allowed_content_types"]:
        raise IngestionError("import_type_disallowed")
    clean_url, _ = approved_url(url, source["approved_hosts"])
    raw = fetch_content(clean_url, source["approved_hosts"], {content_type}, max_payload(source))
    extracted, parser_version = extract_document(raw, content_type, max_bytes=max_payload(source))
    reference = "url-" + sha256(clean_url.encode("utf-8")).hexdigest()[:32]
    candidate = Candidate(reference, extracted, sha256(raw).digest(), published_on, language, parser_version)
    version_id, _, reason = capture(db, source, candidate)
    if reason is None:
        db.execute("UPDATE evidence.documents SET original_reference = %s WHERE source_id = %s AND canonical_reference = %s",
                   (clean_url, source["source_id"], reference))
        enqueue(db, "screen_version", source, f"screen:{version_id}:{source['ingestion_generation']}",
                version_id, "screening_required")
    return version_id, reason


def record_feed_items(db, source, items):
    window = source["reporting_window"]
    for item in items:
        if window is not None and (item.language != "en" or not window.contains(item.published_on)):
            mark_citation_unavailable(db, source, item.reference, missing_ok=True)
            continue
        version_id, _, reason = capture(db, source, item)
        if reason is None:
            generation = source["ingestion_generation"]
            enqueue(db, "screen_version", source, f"screen:{version_id}:{generation}", version_id, "screening_required")


def extraction_text(db, job_id: int, *, manual: bool = False):
    row = db.execute("SELECT * FROM evidence.screened_extraction_input(%s, %s)", (job_id, manual)).fetchone()
    if row is None:
        raise IngestionError("extraction_disallowed")
    return row


def mark_citation_unavailable(db, source, reference: str, *, missing_ok=False):
    document = db.execute("""
        UPDATE evidence.documents SET citation_unavailable = true, ingestion_revision = ingestion_revision + 1
        WHERE source_id = %s AND canonical_reference = %s AND NOT citation_unavailable
        RETURNING document_id, latest_version_id, ingestion_revision
        """, (source["source_id"], reference)).fetchone()
    if document is None and not missing_ok and not db.execute("""
        SELECT 1 FROM evidence.documents WHERE source_id = %s AND canonical_reference = %s
        """, (source["source_id"], reference)).fetchone():
        raise IngestionError("reference_unknown")
    if document and document["latest_version_id"]:
        key = f"citation:{document['document_id']}:{document['ingestion_revision']}"
        enqueue(db, "review_document", source, key, document["latest_version_id"], "citation_unavailable")


def purge_expired(db, source) -> int:
    result = db.execute("""
        DELETE FROM evidence.document_version_content p
        USING evidence.document_versions v, evidence.documents d
        WHERE p.version_id = v.version_id AND v.document_id = d.document_id AND d.source_id = %s
          AND p.snapshot_reference IS NULL AND EXISTS (
              SELECT 1 FROM evidence.ingestion_observations o WHERE o.version_id = p.version_id AND o.screened_at IS NOT NULL
          )
          AND (%s OR NOT EXISTS (
              SELECT 1 FROM evidence.ingestion_observations o WHERE o.version_id = p.version_id
                AND o.screened_at > now() - make_interval(days => %s)
          ))
        """, (source["source_id"], source["retention_class"] != "internal", source["retention_days"])).rowcount
    return result + db.execute("""
        WITH expired AS (
            SELECT pair_id,original_span_id,translated_span_id FROM evidence.translation_pairs
            WHERE source_id=%s AND (expires_at<=clock_timestamp() OR source_generation<>%s OR %s)
        ), removed_transliterations AS (
            DELETE FROM evidence.translation_transliterations n USING expired t WHERE t.pair_id=n.pair_id
        )
        DELETE FROM evidence.document_version_content p
        USING expired t, evidence.evidence_spans s
        WHERE s.span_id IN (t.original_span_id,t.translated_span_id) AND p.version_id=s.version_id
        """, (source["source_id"], source["ingestion_generation"],
              source["state"] != "active" or source["retention_class"] != "internal"
              or not source["permission_valid"])).rowcount
