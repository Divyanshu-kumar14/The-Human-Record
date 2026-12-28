-- Earlier jobs have an unknown enqueue time; do not invent historical measurements.
ALTER TABLE evidence.jobs ADD COLUMN enqueued_at timestamptz;
ALTER TABLE evidence.jobs ALTER COLUMN enqueued_at SET DEFAULT clock_timestamp();

CREATE TABLE evidence.fetch_attempts (
    lease_token uuid PRIMARY KEY,
    job_id bigint NOT NULL REFERENCES evidence.jobs ON DELETE RESTRICT,
    attempt integer NOT NULL CHECK (attempt > 0),
    completed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    success boolean NOT NULL,
    latency_ms integer NOT NULL CHECK (latency_ms >= 0)
);
CREATE INDEX fetch_attempts_completed ON evidence.fetch_attempts (completed_at);
