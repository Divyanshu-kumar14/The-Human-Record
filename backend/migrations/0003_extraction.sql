CREATE VIEW evidence.extraction_jobs AS
SELECT * FROM evidence.jobs WHERE kind = 'extract_version' WITH LOCAL CHECK OPTION;

CREATE TYPE evidence.extraction_input AS (
    version_id uuid, normalized_text text, external_processing_allowed boolean, content_sha256 bytea,
    normalized_sha256 bytea, normalization_version text, policy_version text, published_on date
);

CREATE FUNCTION evidence.screened_extraction_input(job bigint, for_manual boolean)
RETURNS SETOF evidence.extraction_input LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT j.version_id, p.normalized_text, s.external_processing_allowed, v.content_sha256,
           v.normalized_sha256, v.normalization_version, v.policy_version, v.published_on
    FROM evidence.extraction_jobs j
    JOIN evidence.source_registry s ON s.source_id = j.source_id AND s.ingestion_generation = j.generation
    JOIN evidence.ingestion_observations o ON (o.version_id, o.generation) = (j.version_id, j.generation)
    JOIN evidence.document_versions v ON v.version_id = j.version_id
    JOIN evidence.documents d ON d.document_id = v.document_id AND d.source_id = s.source_id
        AND d.latest_version_id = j.version_id
    JOIN evidence.document_version_content p ON p.version_id = j.version_id
    WHERE j.job_id = job AND (for_manual OR j.state IN ('pending', 'running'))
      AND s.state = 'active' AND s.retention_class = 'internal' AND o.screening = 'screened'
      AND s.policy_version = o.policy_version AND o.policy_version = v.policy_version
      AND NOT d.citation_unavailable AND p.normalized_text IS NOT NULL AND p.snapshot_reference IS NULL
      AND o.screened_at > clock_timestamp() - make_interval(days => s.retention_days)
    FOR SHARE OF s, d, p;
$$;

CREATE FUNCTION evidence.model_extraction_input(job bigint)
RETURNS SETOF evidence.extraction_input LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT p.* FROM evidence.screened_extraction_input(job, false) p
    WHERE p.external_processing_allowed AND NOT EXISTS (
        SELECT 1 FROM evidence.evidence_spans s WHERE s.version_id = p.version_id AND s.sensitivity = 'restricted'
    );
$$;

REVOKE ALL ON FUNCTION evidence.screened_extraction_input(bigint, boolean) FROM PUBLIC;
REVOKE ALL ON FUNCTION evidence.model_extraction_input(bigint) FROM PUBLIC;

CREATE TABLE evidence.extraction_runs (
    job_id bigint PRIMARY KEY REFERENCES evidence.jobs (job_id) ON DELETE RESTRICT,
    extractor_version text NOT NULL,
    prompt_version text NOT NULL,
    schema_version text NOT NULL,
    mode text NOT NULL CHECK (mode IN ('model', 'cache', 'manual')),
    hold_reason text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE evidence.extraction_candidates (
    job_id bigint NOT NULL REFERENCES evidence.extraction_runs (job_id) ON DELETE RESTRICT,
    span_id uuid NOT NULL REFERENCES evidence.evidence_spans (span_id) ON DELETE RESTRICT,
    part integer NOT NULL CHECK (part BETWEEN 0 AND 4),
    claim_id uuid NOT NULL,
    revision integer NOT NULL,
    PRIMARY KEY (job_id, span_id, part),
    FOREIGN KEY (claim_id, revision) REFERENCES evidence.claim_revisions (claim_id, revision) ON DELETE RESTRICT
);
CREATE INDEX extraction_candidate_history ON evidence.extraction_candidates (span_id, part, job_id DESC);

CREATE TABLE evidence.extraction_cache (
    cache_key bytea PRIMARY KEY CHECK (octet_length(cache_key) = 32),
    offsets jsonb NOT NULL CHECK (jsonb_typeof(offsets) = 'array' AND jsonb_array_length(offsets) <= 24)
);

CREATE TABLE evidence.extraction_attempts (
    attempt_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id bigint NOT NULL REFERENCES evidence.jobs (job_id) ON DELETE RESTRICT,
    attempt integer NOT NULL CHECK (attempt > 0),
    reserved_microusd integer NOT NULL CHECK (reserved_microusd > 0),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    outcome text,
    UNIQUE (job_id, attempt)
);
CREATE INDEX extraction_attempts_started ON evidence.extraction_attempts (started_at);
