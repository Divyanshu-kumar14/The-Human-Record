from random import randint
from time import monotonic

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from . import gdelt, hdx
from .feed import IngestionError, fetch_feed, parse_feed
from .reliefweb import fetch_reports as fetch_reliefweb_reports, parse_reports as parse_reliefweb_reports
from .store import enqueue, expire_permissions, load_source, max_payload, pause_source, record_feed_items

MAX_ATTEMPTS = 5


def schedule(db) -> int:
    expire_permissions(db)
    return db.execute("""
        WITH due AS (
            SELECT s.source_id, s.ingestion_generation FROM evidence.source_registry s
            WHERE s.state = 'active'
              AND ((s.connector_type = 'rss' AND s.feed_url IS NOT NULL)
                   OR (s.connector_type = 'api' AND s.api_endpoint IS NOT NULL))
              AND s.next_poll_at <= now()
              AND NOT EXISTS (SELECT 1 FROM evidence.jobs j WHERE j.source_id = s.source_id
                  AND j.kind = 'poll_source' AND j.state IN ('pending', 'running'))
            ORDER BY s.next_poll_at, s.source_id LIMIT 20 FOR UPDATE OF s SKIP LOCKED
        )
        INSERT INTO evidence.jobs (kind, source_id, generation, idempotency_key)
        SELECT 'poll_source', source_id, ingestion_generation, 'poll:' || gen_random_uuid() FROM due
        ON CONFLICT DO NOTHING
        """).rowcount


def claim_poll(db):
    return db.execute("""
        WITH ready AS (
            SELECT j.job_id, j.attempt_count >= %(attempts)s AS exhausted FROM evidence.jobs j
            JOIN evidence.source_registry s USING (source_id)
            WHERE j.kind = 'poll_source' AND (
                (j.state = 'pending' AND j.next_attempt_at <= now())
                OR (j.state = 'running' AND j.lease_until <= now())
            ) AND (s.next_poll_at <= now() OR j.generation <> s.ingestion_generation OR j.attempt_count >= %(attempts)s)
            ORDER BY j.next_attempt_at, j.job_id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
        )
        UPDATE evidence.jobs j SET state = CASE WHEN ready.exhausted THEN 'dead' ELSE 'running' END,
            lease_token = CASE WHEN NOT ready.exhausted THEN gen_random_uuid() END,
            lease_until = CASE WHEN NOT ready.exhausted THEN now() + interval '60 seconds' END,
            attempt_count = j.attempt_count + CASE WHEN ready.exhausted THEN 0 ELSE 1 END,
            last_error = CASE WHEN ready.exhausted THEN 'lease_exhausted' ELSE j.last_error END
        FROM ready WHERE j.job_id = ready.job_id RETURNING j.*
        """, {"attempts": MAX_ATTEMPTS}).fetchone()


def lock_lease(db, job, *, extraction=False):
    table = sql.Identifier("evidence", "extraction_jobs" if extraction else "jobs")
    if not db.execute(sql.SQL("""
        SELECT job_id FROM {} WHERE job_id = %s AND state = 'running' AND lease_token = %s
            AND lease_until > clock_timestamp() FOR UPDATE
        """).format(table), (job["job_id"], job["lease_token"])).fetchone():
        raise IngestionError("lease_lost")


def current_poll(source, job) -> bool:
    is_rss = source["connector_type"] == "rss" and source["feed_url"] is not None
    is_api = source["connector_type"] == "api" and source.get("api_endpoint") is not None
    return (source["state"] == "active" and source["permission_valid"]
            and source["reporting_window_approved"]
            and (is_rss or is_api)
            and source["ingestion_generation"] == job["generation"])


def record_health(db, source, outcome: str):
    transition = db.execute("""
        INSERT INTO evidence.source_ingestion_health AS health (source_id, outcome) VALUES (%s, %s)
        ON CONFLICT (source_id) DO UPDATE SET outcome = excluded.outcome,
            revision = health.revision + 1, observed_at = now() WHERE health.outcome <> excluded.outcome
        RETURNING revision
        """, (source["source_id"], outcome)).fetchone()
    if transition and outcome != "available":
        enqueue(db, "review_source", source, f"health:{source['source_id']}:{transition['revision']}", reason=outcome)


def finish(db, job, state: str, error: str | None = None, delay: int = 0, *, extraction=False):
    table = sql.Identifier("evidence", "extraction_jobs" if extraction else "jobs")
    db.execute(sql.SQL("""
        UPDATE {} SET state = %s, lease_until = NULL, lease_token = NULL,
            last_error = %s, next_attempt_at = now() + make_interval(secs => %s)
        WHERE job_id = %s AND lease_token = %s
        """).format(table), (state, error, delay, job["job_id"], job["lease_token"]))


def _record_sync(db, source_id: str, *, error: str | None = None) -> None:
    if error is None:
        db.execute("""
            UPDATE evidence.source_registry
            SET last_sync_at = clock_timestamp(), last_error = NULL, retry_count = 0
            WHERE source_id = %s
            """, (source_id,))
    else:
        db.execute("""
            UPDATE evidence.source_registry
            SET last_error = %s, retry_count = retry_count + 1
            WHERE source_id = %s
            """, (error[:200], source_id))


def work_once(dsn: str) -> str:
    with psycopg.connect(dsn, row_factory=dict_row) as db:
        job = claim_poll(db)
    if job is None:
        return "idle"
    if job["state"] == "dead":
        return "dead"

    try:
        with psycopg.connect(dsn, row_factory=dict_row) as db:
            source = load_source(db, job["source_id"])
            lock_lease(db, job)
            if not current_poll(source, job):
                raise IngestionError("source_policy_changed")
            if not db.execute("""
                UPDATE evidence.source_registry SET next_poll_at = clock_timestamp() + make_interval(secs => min_poll_interval_seconds)
                WHERE source_id = %s AND next_poll_at <= clock_timestamp() RETURNING source_id
                """, (source["source_id"],)).fetchone():
                raise IngestionError("poll_not_due", retryable=True)

        started = monotonic()
        success = False
        items = []
        deferred_reason = None
        endpoint = source.get("api_endpoint") or ""
        is_gdelt = source["connector_type"] == "api" and endpoint.startswith(gdelt.GDELT_DOC_URL)
        is_hdx = source["connector_type"] == "api" and endpoint.startswith(hdx.HDX_SEARCH_URL)
        meta = source.get("source_metadata") if isinstance(source.get("source_metadata"), dict) else {}
        try:
            if is_gdelt:
                with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as gdb:
                    result = gdelt.discover(
                        gdb,
                        source,
                        query=str(meta.get("query") or "civilian casualties"),
                        timespan=str(meta.get("timespan") or "24h"),
                        max_records=int(meta.get("max_records") or 10),
                        allowed_domains=meta.get("publisher_allowlist"),
                    )
                if result["status"] == "deferred":
                    deferred_reason = result["reason"]
                else:
                    success = True
            elif is_hdx:
                queries = meta.get("queries") or list(hdx.DEFAULT_HDX_QUERIES)
                rows_limit = int(meta.get("rows") or 10)
                with psycopg.connect(dsn, row_factory=dict_row) as hdb:
                    for q in queries[:10]:
                        datasets = hdx.search_datasets(str(q), rows=rows_limit, max_bytes=max_payload(source))
                        hdx.store_datasets(hdb, source["source_id"], datasets)
                success = True
            elif source["connector_type"] == "api":
                raw = fetch_reliefweb_reports(
                    endpoint=endpoint,
                    max_bytes=max_payload(source),
                    hosts=frozenset(source["approved_hosts"]),
                )
                items = parse_reliefweb_reports(raw)
                success = True
            else:
                items = parse_feed(fetch_feed(source["feed_url"], source["approved_hosts"],
                                              source["allowed_content_types"], max_payload(source)))
                success = True
        finally:
            if deferred_reason is None:
                elapsed_ms = round((monotonic() - started) * 1000)
                with psycopg.connect(dsn) as db:
                    db.execute("""
                        INSERT INTO evidence.fetch_attempts (lease_token, job_id, attempt, success, latency_ms)
                        VALUES (%s, %s, %s, %s, %s)
                        """, (job["lease_token"], job["job_id"], job["attempt_count"], success, elapsed_ms))
        if deferred_reason is not None:
            delay = gdelt.MIN_INTERVAL_SECONDS + randint(1, 5)
            with psycopg.connect(dsn, row_factory=dict_row) as db:
                lock_lease(db, job)
                db.execute("UPDATE evidence.source_registry SET next_poll_at = clock_timestamp() + make_interval(secs => %s) WHERE source_id = %s",
                           (delay, job["source_id"]))
                db.execute("UPDATE evidence.jobs SET attempt_count = greatest(0, attempt_count - 1) WHERE job_id = %s",
                           (job["job_id"],))
                finish(db, job, "pending", deferred_reason, delay)
            return "deferred"
        with psycopg.connect(dsn, row_factory=dict_row) as db:
            source = load_source(db, job["source_id"])
            lock_lease(db, job)
            if not current_poll(source, job):
                raise IngestionError("source_policy_changed")
            if items:
                record_feed_items(db, source, items)
            record_health(db, source, "available")
            _record_sync(db, source["source_id"])
            finish(db, job, "done")
        return "done"
    except IngestionError as error:
        if error.code == "lease_lost":
            return "lease_lost"
        with psycopg.connect(dsn, row_factory=dict_row) as db:
            source = load_source(db, job["source_id"])
            try:
                lock_lease(db, job)
            except IngestionError:
                return "lease_lost"
            if not current_poll(source, job):
                finish(db, job, "dead", "source_policy_changed")
                return "dead"
            _record_sync(db, source["source_id"], error=error.code)
            if error.retryable and job["attempt_count"] < MAX_ATTEMPTS:
                delay = min(300, 5 * 2 ** job["attempt_count"]) + randint(0, 5)
                finish(db, job, "pending", error.code, delay)
                return "retry"
            record_health(db, source, error.code)
            if error.code == "source_access_denied":
                pause_source(db, source["source_id"], error.code)
            finish(db, job, "dead", error.code)
            return "dead"


def replay(db, job_id: int) -> bool:
    job = db.execute("SELECT source_id FROM evidence.jobs WHERE job_id = %s", (job_id,)).fetchone()
    if job is None:
        return False
    source = load_source(db, job["source_id"])
    if source["state"] != "active" or not source["permission_valid"] or source["connector_type"] not in ("rss", "api"):
        return False
    return bool(db.execute("""
        UPDATE evidence.jobs j SET state = 'pending', attempt_count = 0, next_attempt_at = now(),
            enqueued_at = clock_timestamp(), last_error = NULL
        WHERE j.job_id = %s AND j.kind = 'poll_source' AND j.state = 'dead' AND j.generation = %s
          AND NOT EXISTS (SELECT 1 FROM evidence.jobs other WHERE other.source_id = j.source_id
              AND other.kind = 'poll_source' AND other.state IN ('pending', 'running'))
        """, (job_id, source["ingestion_generation"])).rowcount)


def list_dead_letters(db, limit: int = 50):
    return db.execute("""
        SELECT job_id, kind, source_id, version_id, attempt_count, last_error, enqueued_at
        FROM evidence.jobs WHERE state = 'dead'
        ORDER BY job_id DESC LIMIT %s
        """, (min(max(1, limit), 200),)).fetchall()
