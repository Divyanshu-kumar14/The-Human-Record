from random import randint
from time import monotonic

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from .feed import IngestionError, fetch_feed, parse_feed
from .store import enqueue, expire_permissions, load_source, max_payload, pause_source, record_feed_items

MAX_ATTEMPTS = 5


def schedule(db) -> int:
    expire_permissions(db)
    return db.execute("""
        WITH due AS (
            SELECT s.source_id, s.ingestion_generation FROM evidence.source_registry s
            WHERE s.state = 'active' AND s.connector_type = 'rss' AND s.feed_url IS NOT NULL AND s.next_poll_at <= now()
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
    return (source["state"] == "active" and source["permission_valid"]
            and source["reporting_window_approved"]
            and source["connector_type"] == "rss" and source["feed_url"] is not None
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
        try:
            items = parse_feed(fetch_feed(source["feed_url"], source["approved_hosts"],
                                         source["allowed_content_types"], max_payload(source)))
            success = True
        finally:
            elapsed_ms = round((monotonic() - started) * 1000)
            with psycopg.connect(dsn) as db:
                db.execute("""
                    INSERT INTO evidence.fetch_attempts (lease_token, job_id, attempt, success, latency_ms)
                    VALUES (%s, %s, %s, %s, %s)
                    """, (job["lease_token"], job["job_id"], job["attempt_count"], success, elapsed_ms))
        with psycopg.connect(dsn, row_factory=dict_row) as db:
            source = load_source(db, job["source_id"])
            lock_lease(db, job)
            if not current_poll(source, job):
                raise IngestionError("source_policy_changed")
            record_feed_items(db, source, items)
            record_health(db, source, "available")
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
    if source["state"] != "active" or not source["permission_valid"] or source["connector_type"] != "rss":
        return False
    return bool(db.execute("""
        UPDATE evidence.jobs j SET state = 'pending', attempt_count = 0, next_attempt_at = now(),
            enqueued_at = clock_timestamp(), last_error = NULL
        WHERE j.job_id = %s AND j.kind = 'poll_source' AND j.state = 'dead' AND j.generation = %s
          AND NOT EXISTS (SELECT 1 FROM evidence.jobs other WHERE other.source_id = j.source_id
              AND other.kind = 'poll_source' AND other.state IN ('pending', 'running'))
        """, (job_id, source["ingestion_generation"])).rowcount)
