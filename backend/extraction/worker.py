import re
from hashlib import sha256

import psycopg
from psycopg.rows import dict_row

from ..ingestion.feed import IngestionError
from ..ingestion.queue import finish, lock_lease
from ..ingestion.store import extraction_text
from .provider import ExtractorResult, request_payload
from .store import cache_key, cached_spans, put_cache, save_run
from .validation import check_context, decode_response

MAX_ATTEMPTS = 3
PROVIDER_LOCK = 20867405


def claim_job(db):
    return db.execute("""
        WITH ready AS (
            SELECT job_id, attempt_count >= %(limit)s AS exhausted FROM evidence.extraction_jobs
            WHERE (state = 'pending' AND next_attempt_at <= now()) OR (state = 'running' AND lease_until <= now())
            ORDER BY next_attempt_at, job_id LIMIT 1 FOR UPDATE SKIP LOCKED
        )
        UPDATE evidence.extraction_jobs j SET state = CASE WHEN ready.exhausted THEN 'dead' ELSE 'running' END,
            lease_token = CASE WHEN NOT ready.exhausted THEN gen_random_uuid() END,
            lease_until = CASE WHEN NOT ready.exhausted THEN now() + interval '60 seconds' END,
            attempt_count = j.attempt_count + CASE WHEN ready.exhausted THEN 0 ELSE 1 END,
            last_error = CASE WHEN ready.exhausted THEN 'lease_exhausted' ELSE j.last_error END
        FROM ready WHERE j.job_id = ready.job_id RETURNING j.*
        """, {"limit": MAX_ATTEMPTS}).fetchone()


def model_input(db, job_id):
    source = db.execute("SELECT * FROM evidence.model_extraction_input(%s)", (job_id,)).fetchone()
    if source is None:
        raise IngestionError("model_input_disallowed")
    lang_row = db.execute(
        "SELECT language FROM evidence.document_versions WHERE version_id = %s",
        (source["version_id"],),
    ).fetchone()
    source["language"] = lang_row["language"] if lang_row else "en"
    return source


def _is_english(language: str) -> bool:
    code = (language or "en").lower()
    return code == "en" or code.startswith("en-")


def provider_limit(db, cost: int, daily_budget: int, *, rpm_limit: int = 10) -> tuple[str | None, int]:
    circuit = db.execute("""
        SELECT CASE WHEN count(*) FILTER (WHERE outcome IS DISTINCT FROM 'ok' AND outcome IS DISTINCT FROM 'skipped') = 3
            THEN ceil(extract(epoch FROM max(started_at) + interval '2 minutes' - clock_timestamp()))::int
            ELSE 0 END AS delay
        FROM (SELECT outcome, started_at FROM evidence.extraction_attempts ORDER BY attempt_id DESC LIMIT 3) recent
        """).fetchone()
    if circuit["delay"] > 0:
        return "circuit_open", circuit["delay"]
    if rpm_limit > 0:
        rate = db.execute("""
            SELECT count(*) AS recent,
                coalesce(ceil(extract(epoch FROM min(started_at) + interval '60 seconds' - clock_timestamp()))::int, 60) AS delay
            FROM evidence.extraction_attempts WHERE started_at >= clock_timestamp() - interval '60 seconds'
            """).fetchone()
        if rate["recent"] >= rpm_limit:
            return "rate_limited", max(1, rate["delay"])
    spend = db.execute("""
        SELECT coalesce(sum(reserved_microusd), 0) AS reserved,
            ceil(extract(epoch FROM date_trunc('day', now(), 'UTC') + interval '24 hours' - now()))::int AS delay
        FROM evidence.extraction_attempts WHERE started_at >= date_trunc('day', now(), 'UTC')
        """).fetchone()
    if spend["reserved"] + cost > daily_budget:
        return "daily_budget", spend["delay"]
    return None, 0


def work_once(dsn: str, provider, *, extractor: str, attempt_cost: int, daily_budget: int,
              rpm_limit: int = 10) -> str:
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", extractor)
            or not 0 < attempt_cost <= min(daily_budget, 2**31 - 1)
            or not 0 <= rpm_limit <= 1000):
        raise IngestionError("invalid_model_configuration")
    with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as db:
        # Keep the spend reservation and provider probe single-flight across processes.
        if not db.execute("SELECT pg_try_advisory_lock(%s) AS acquired", (PROVIDER_LOCK,)).fetchone()["acquired"]:
            return "busy"
        job = claim_job(db)
        if job is None:
            return "idle"
        if job["state"] == "dead":
            return "dead"
        job_id = job["job_id"]
        attempt_id = None
        contacted = False
        try:
            with db.transaction():
                lock_lease(db, job, extraction=True)
                source = model_input(db, job_id)
                text = source["normalized_text"]
                if not _is_english(source["language"]):
                    save_run(db, job_id, source, extractor, "model", [], hold="translation_required")
                    finish(db, job, "done", "translation_required", extraction=True)
                    return "held"
                try:
                    check_context(text)
                    if sha256(text.encode()).digest() != source["normalized_sha256"]:
                        raise IngestionError("text_hash_mismatch")
                    payload = request_payload(source)
                except IngestionError as hold:
                    save_run(db, job_id, source, extractor, "model", [], hold=hold.code)
                    finish(db, job, "done", hold.code, extraction=True)
                    return "held"
                key = cache_key(source, extractor)
                spans = cached_spans(db, key, text)
                if spans is not None:
                    hold = save_run(db, job_id, source, extractor, "cache", spans)
                    finish(db, job, "done", hold, extraction=True)
                    return "held" if hold else "done"
                deferred, delay = provider_limit(db, attempt_cost, daily_budget, rpm_limit=rpm_limit)
                if deferred:
                    db.execute("UPDATE evidence.extraction_jobs SET attempt_count = attempt_count - 1 WHERE job_id = %s", (job_id,))
                    finish(db, job, "pending", deferred, delay, extraction=True)
                    return "deferred"
                attempt_id = db.execute("""
                    INSERT INTO evidence.extraction_attempts (job_id, attempt, reserved_microusd) VALUES (%s, %s, %s)
                    RETURNING attempt_id
                    """, (job_id, job["attempt_count"], attempt_cost)).fetchone()["attempt_id"]
            with db.transaction():
                lock_lease(db, job, extraction=True)
                # Keep the source permission and retained version locked while the broker has the text.
                source = model_input(db, job_id)
                if key != cache_key(source, extractor) or payload != request_payload(source):
                    raise IngestionError("model_input_changed")
                contacted = True
                raw_result = provider(payload)
                if isinstance(raw_result, ExtractorResult):
                    meta = raw_result
                    raw_bytes = raw_result.raw
                else:
                    meta = ExtractorResult(raw=raw_result)
                    raw_bytes = raw_result
                spans = decode_response(raw_bytes)
                hold = save_run(db, job_id, source, extractor, "model", spans)
                if hold is None or hold == "abstained":
                    put_cache(db, key, spans)
                db.execute("""
                    UPDATE evidence.extraction_attempts
                    SET outcome = 'ok', provider = %s, model = %s, input_tokens = %s,
                        output_tokens = %s, cached_tokens = %s, actual_microusd = %s, http_status = %s
                    WHERE attempt_id = %s
                    """, (meta.provider, meta.model, meta.input_tokens, meta.output_tokens,
                          meta.cached_tokens, meta.actual_microusd, meta.http_status, attempt_id))
                finish(db, job, "done", hold, extraction=True)
                return "held" if hold else "done"
        except IngestionError as error:
            with db.transaction():
                if attempt_id is not None:
                    db.execute("UPDATE evidence.extraction_attempts SET outcome = %s WHERE attempt_id = %s",
                               (error.code if contacted else "skipped", attempt_id))
                try:
                    lock_lease(db, job, extraction=True)
                except IngestionError:
                    return "lease_lost"
                retry = error.retryable and job["attempt_count"] < MAX_ATTEMPTS
                finish(db, job, "pending" if retry else "dead", error.code,
                       5 * 2 ** job["attempt_count"] if retry else 0, extraction=True)
                return "retry" if retry else "dead"


def manual_draft(dsn: str, job_id: int, raw: bytes) -> str:
    try:
        spans = decode_response(raw)
    except IngestionError:
        raise IngestionError("manual_invalid_input") from None
    with psycopg.connect(dsn, row_factory=dict_row) as db:
        job = db.execute("""
            SELECT *, state = 'running' AND lease_until > clock_timestamp() AS busy
            FROM evidence.extraction_jobs WHERE job_id = %s FOR UPDATE
            """, (job_id,)).fetchone()
        if job is None:
            raise IngestionError("job_unknown")
        if job["busy"]:
            raise IngestionError("job_in_use")
        if job["state"] == "done":
            return "already_drafted"
        source = extraction_text(db, job_id, manual=True)
        hold = save_run(db, job_id, source, "manual-1", "manual", spans)
        db.execute("""
            UPDATE evidence.extraction_jobs SET state = 'done', lease_until = NULL, lease_token = NULL, last_error = %s
            WHERE job_id = %s
            """, (hold, job_id))
        return "held" if hold else "done"


def reprocess(dsn: str, job_id: int, request_id) -> int:
    with psycopg.connect(dsn, row_factory=dict_row) as db:
        job = db.execute("SELECT * FROM evidence.extraction_jobs WHERE job_id = %s FOR UPDATE", (job_id,)).fetchone()
        if job is None or job["state"] not in ("done", "dead"):
            raise IngestionError("job_not_closed")
        extraction_text(db, job_id, manual=True)
        key = f"reprocess:{job_id}:{request_id}"
        db.execute("""
            INSERT INTO evidence.jobs (kind, source_id, version_id, generation, idempotency_key, reason)
            VALUES ('extract_version', %s, %s, %s, %s, 'reprocess') ON CONFLICT (idempotency_key) DO NOTHING
            """, (job["source_id"], job["version_id"], job["generation"], key))
        return db.execute("SELECT job_id FROM evidence.extraction_jobs WHERE idempotency_key = %s", (key,)).fetchone()["job_id"]
