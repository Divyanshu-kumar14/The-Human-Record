import json
from hashlib import sha256

from psycopg.types.json import Jsonb

from ..ingestion.feed import IngestionError
from .provider import PROMPT_VERSION, SCHEMA_VERSION
from .validation import validate


def cache_key(source: dict, extractor: str) -> bytes:
    parts = [source["content_sha256"].hex(), source["normalized_sha256"].hex(), source["normalization_version"],
             extractor, PROMPT_VERSION, SCHEMA_VERSION, source["policy_version"]]
    return sha256(json.dumps(parts, separators=(",", ":")).encode()).digest()


def cached_spans(db, key: bytes, text: str) -> list[dict] | None:
    row = db.execute("SELECT offsets FROM evidence.extraction_cache WHERE cache_key = %s", (key,)).fetchone()
    if row is None:
        return None
    return [dict(start=start, end=end, quote=text[start:end]) for start, end in row["offsets"]]


def put_cache(db, key: bytes, spans: list[dict]):
    db.execute("INSERT INTO evidence.extraction_cache VALUES (%s, %s) ON CONFLICT DO NOTHING",
               (key, Jsonb([[span["start"], span["end"]] for span in spans])))


def save_run(db, job_id: int, source: dict, extractor: str, mode: str, spans: list[dict], *, hold=None) -> str | None:
    version_id = source["version_id"]
    groups = []
    if hold is None:
        try:
            text = source["normalized_text"]
            if sha256(text.encode()).digest() != source["normalized_sha256"]:
                raise IngestionError("text_hash_mismatch")
            groups = validate(text, spans)
        except IngestionError as error:
            hold = error.code
    # Serializes model and manual revision allocation for this source version.
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 503))", (str(version_id),))
    if not hold and db.execute("""
        SELECT 1 FROM evidence.evidence_spans WHERE version_id = %s AND sensitivity = 'restricted'
        """, (version_id,)).fetchone():
        hold = "restricted_span"
    db.execute("""
        INSERT INTO evidence.extraction_runs (job_id, extractor_version, prompt_version, schema_version, mode, hold_reason)
        VALUES (%s, %s, %s, %s, %s, %s)
        """, (job_id, extractor, PROMPT_VERSION, SCHEMA_VERSION, mode, hold))
    if hold:
        return hold
    for start, end, rows in groups:
        span = db.execute("""
            INSERT INTO evidence.evidence_spans (version_id, start_offset, end_offset, sensitivity)
            VALUES (%s, %s, %s, 'internal') ON CONFLICT (version_id, start_offset, end_offset) DO NOTHING
            RETURNING span_id
            """, (version_id, start, end)).fetchone()
        if span is None:
            span = db.execute("""
                SELECT span_id FROM evidence.evidence_spans WHERE version_id = %s AND start_offset = %s AND end_offset = %s
                """, (version_id, start, end)).fetchone()
        parent = None
        for part, row in enumerate(rows):
            candidate = append_revision(db, source, span["span_id"], part, row, parent)
            db.execute("""
                INSERT INTO evidence.extraction_candidates (job_id, span_id, part, claim_id, revision)
                VALUES (%s, %s, %s, %s, %s)
                """, (job_id, span["span_id"], part, candidate["claim_id"], candidate["revision"]))
            if part == 0:
                parent = candidate
    return None


def append_revision(db, source, span_id, part, row, parent):
    prior = db.execute("""
        SELECT claim_id, revision FROM evidence.extraction_candidates
        WHERE span_id = %s AND part = %s ORDER BY revision DESC LIMIT 1
        """, (span_id, part)).fetchone()
    values = row | dict(
        claim_id=prior["claim_id"] if prior else None, revision=prior["revision"] + 1 if prior else 1,
        policy_version=source["policy_version"], reported_on=source["published_on"],
        parent_claim_id=parent["claim_id"] if parent else None, parent_claim_revision=parent["revision"] if parent else None,
    )
    claim = db.execute("""
        INSERT INTO evidence.claim_revisions (
            claim_id, revision, policy_version, harm_type, population, population_detail, scope,
            value_kind, lower_bound, upper_bound, approximate_value, comparator, qualifier, original_expression,
            reported_on, period_start, period_end, event_start, event_end, event_date_precision,
            parent_claim_id, parent_claim_revision
        ) VALUES (
            coalesce(%(claim_id)s, gen_random_uuid()), %(revision)s, %(policy_version)s, %(harm_type)s,
            %(population)s, %(population_detail)s, %(scope)s, %(value_kind)s, %(lower_bound)s, %(upper_bound)s,
            %(approximate_value)s, %(comparator)s, %(qualifier)s, %(original_expression)s,
            %(reported_on)s, %(period_start)s, %(period_end)s, %(event_start)s, %(event_end)s, %(event_date_precision)s,
            %(parent_claim_id)s, %(parent_claim_revision)s
        ) RETURNING claim_id, revision
        """, values).fetchone()
    db.execute("""
        INSERT INTO evidence.claim_evidence (claim_id, claim_revision, span_id, relationship)
        VALUES (%s, %s, %s, 'supports')
        """, (claim["claim_id"], claim["revision"], span_id))
    return claim
