ALTER TABLE evidence.source_registry
    ADD COLUMN feed_url text,
    ADD COLUMN ingestion_generation bigint NOT NULL DEFAULT 1,
    ADD COLUMN next_poll_at timestamptz NOT NULL DEFAULT now();

ALTER TABLE evidence.documents
    ADD COLUMN latest_version_id uuid REFERENCES evidence.document_versions (version_id) ON DELETE RESTRICT,
    ADD COLUMN ingestion_revision bigint NOT NULL DEFAULT 0,
    ADD COLUMN citation_unavailable boolean NOT NULL DEFAULT false;

CREATE TABLE evidence.ingestion_observations (
    version_id uuid REFERENCES evidence.document_versions (version_id) ON DELETE RESTRICT,
    generation bigint,
    policy_version text NOT NULL REFERENCES evidence.policy_versions (version) ON DELETE RESTRICT,
    screening text NOT NULL CHECK (screening IN ('pending', 'blocked', 'screened')),
    reason text,
    archive_status text NOT NULL CHECK (archive_status IN ('prohibited', 'unsafe', 'unavailable', 'pending', 'successful')),
    screened_at timestamptz,
    PRIMARY KEY (version_id, generation),
    CHECK ((screening = 'screened') = (screened_at IS NOT NULL))
);

CREATE TABLE evidence.source_ingestion_health (
    source_id text PRIMARY KEY REFERENCES evidence.source_registry (source_id) ON DELETE RESTRICT,
    revision bigint NOT NULL DEFAULT 1,
    outcome text NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE evidence.jobs (
    job_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('poll_source', 'screen_version', 'extract_version', 'review_document', 'review_source')),
    source_id text NOT NULL REFERENCES evidence.source_registry (source_id) ON DELETE RESTRICT,
    version_id uuid REFERENCES evidence.document_versions (version_id) ON DELETE RESTRICT,
    generation bigint NOT NULL,
    idempotency_key text NOT NULL UNIQUE,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'running', 'done', 'dead')),
    attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    lease_token uuid,
    lease_until timestamptz,
    reason text,
    last_error text,
    CHECK ((version_id IS NULL) = (kind IN ('poll_source', 'review_source'))),
    CHECK ((state = 'running' AND num_nonnulls(lease_token, lease_until) = 2)
        OR (state <> 'running' AND num_nonnulls(lease_token, lease_until) = 0))
);

CREATE UNIQUE INDEX jobs_open_poll_idx ON evidence.jobs (source_id)
    WHERE kind = 'poll_source' AND state IN ('pending', 'running');
CREATE INDEX jobs_pending_idx ON evidence.jobs (kind, next_attempt_at, job_id) WHERE state = 'pending';
CREATE INDEX jobs_running_idx ON evidence.jobs (kind, lease_until) WHERE state = 'running';
CREATE INDEX jobs_version_idx ON evidence.jobs (version_id) WHERE version_id IS NOT NULL;

CREATE FUNCTION evidence.bump_ingestion_generation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.ingestion_generation := OLD.ingestion_generation;
    IF (to_jsonb(NEW) - 'next_poll_at') IS DISTINCT FROM (to_jsonb(OLD) - 'next_poll_at') THEN
        NEW.ingestion_generation := OLD.ingestion_generation + 1;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER source_ingestion_generation BEFORE UPDATE ON evidence.source_registry
FOR EACH ROW EXECUTE FUNCTION evidence.bump_ingestion_generation();

CREATE FUNCTION evidence.queue_source_policy_review() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    UPDATE evidence.jobs SET state = 'dead', last_error = 'source_policy_changed'
    WHERE source_id = NEW.source_id AND state = 'pending'
      AND kind IN ('poll_source', 'screen_version', 'extract_version');

    IF EXISTS (SELECT 1 FROM evidence.documents WHERE source_id = NEW.source_id) THEN
        INSERT INTO evidence.jobs (kind, source_id, generation, idempotency_key, reason)
        VALUES ('review_source', NEW.source_id, NEW.ingestion_generation,
            'policy:' || NEW.source_id || ':' || NEW.ingestion_generation, 'source_policy_changed');
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER source_policy_review AFTER UPDATE ON evidence.source_registry
FOR EACH ROW WHEN (OLD.ingestion_generation <> NEW.ingestion_generation)
EXECUTE FUNCTION evidence.queue_source_policy_review();
