"""Aggregate internal operational measurements without evidence or identity data."""

import json
import os

import psycopg
from psycopg.rows import dict_row


def report(db):
    return db.execute("""
        WITH queue AS (
            SELECT count(*) AS open_jobs, count(enqueued_at) AS measured_jobs,
                percentile_cont(0.5) WITHIN GROUP (
                    ORDER BY extract(epoch FROM now() - enqueued_at)) AS median_age_seconds
            FROM evidence.jobs WHERE state IN ('pending', 'running')
        ), fetched AS (
            SELECT count(*) AS attempts, count(*) FILTER (WHERE success) AS successes,
                round(count(*) FILTER (WHERE success)::numeric / nullif(count(*), 0), 4) AS success_rate,
                percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_latency_ms
            FROM evidence.fetch_attempts WHERE completed_at >= now() - interval '24 hours'
        ), model AS (
            SELECT coalesce(sum(reserved_microusd), 0) AS reserved_microusd,
                coalesce(sum(actual_microusd), 0) AS actual_microusd,
                coalesce(sum(input_tokens), 0) AS input_tokens,
                coalesce(sum(output_tokens), 0) AS output_tokens,
                coalesce(sum(cached_tokens), 0) AS cached_tokens,
                count(*) AS attempts,
                count(*) FILTER (WHERE outcome = 'provider_quota') AS quota_errors
            FROM evidence.extraction_attempts WHERE started_at >= now() - interval '24 hours'
        ), reviewed AS (
            SELECT count(DISTINCT (claim_id, claim_revision)) AS reviewed_items
            FROM evidence.review_decisions WHERE reviewed_at >= now() - interval '24 hours'
                AND action IN ('approve', 'second_approve', 'reject')
        )
        SELECT now() AS as_of, row_to_json(queue) AS queue, row_to_json(fetched) AS fetch_24h,
            model.reserved_microusd, row_to_json(model) AS ai_tokens_24h, reviewed.reviewed_items,
            model.reserved_microusd::numeric / nullif(reviewed.reviewed_items, 0)
                AS reserved_microusd_per_reviewed_item,
            (SELECT coalesce(json_agg(t), '[]') FROM (
                SELECT kind, state, count(*) AS jobs FROM evidence.jobs
                WHERE state = 'dead' OR last_error IS NOT NULL GROUP BY kind, state
            ) t) AS jobs_with_failures,
            (SELECT coalesce(json_agg(t), '[]') FROM (
                SELECT kind, count(*) AS jobs FROM evidence.jobs
                WHERE state = 'dead' GROUP BY kind ORDER BY kind
            ) t) AS dead_letter_jobs,
            (SELECT coalesce(json_agg(t), '[]') FROM (
                SELECT connector_type, state, count(*) AS sources,
                    count(*) FILTER (WHERE external_processing_allowed) AS external_allowed
                FROM evidence.source_registry GROUP BY connector_type, state
            ) t) AS source_coverage,
            (SELECT coalesce(json_agg(t), '[]') FROM (
                SELECT language, count(*) AS versions FROM evidence.document_versions
                GROUP BY language ORDER BY language
            ) t) AS language_coverage,
            (SELECT paused FROM evidence.publication_control) AS publication_paused,
            (SELECT count(*) FROM evidence.publication_outbox WHERE reconciled_at IS NULL)
                AS pending_publication_events
        FROM queue, fetched, model, reviewed
    """).fetchone()


if __name__ == "__main__":
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as connection:
        connection.execute("SET TRANSACTION READ ONLY")
        connection.execute("SET LOCAL statement_timeout = '10s'")
        print(json.dumps(report(connection), default=str, indent=2))
