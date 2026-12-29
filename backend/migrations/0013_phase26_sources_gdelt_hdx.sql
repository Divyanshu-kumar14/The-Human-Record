-- Phase 2.6: sync status metadata, persistent GDELT rate limiter/cache/discovery,
-- separate HDX aggregate datasets table, and cross-feed syndication view.

ALTER TABLE evidence.source_registry
    ADD COLUMN last_sync_at timestamptz,
    ADD COLUMN last_error text,
    ADD COLUMN retry_count integer NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    ADD COLUMN source_metadata jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(source_metadata) = 'object');

-- Do not rotate ingestion_generation (or revoke published records) on routine sync telemetry updates.
CREATE OR REPLACE FUNCTION evidence.bump_ingestion_generation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    volatile_keys text[] := ARRAY['next_poll_at', 'last_sync_at', 'last_error', 'retry_count'];
BEGIN
    NEW.ingestion_generation := OLD.ingestion_generation;
    IF (to_jsonb(NEW) - volatile_keys) IS DISTINCT FROM (to_jsonb(OLD) - volatile_keys) THEN
        NEW.ingestion_generation := OLD.ingestion_generation + 1;
    END IF;
    RETURN NEW;
END;
$$;

-- Shared persistent rate-limit & circuit-breaker state across all worker processes.
CREATE TABLE evidence.connector_rate_limits (
    connector text PRIMARY KEY CHECK (connector ~ '^[a-z][a-z0-9_-]{1,39}$'),
    next_allowed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    consecutive_failures integer NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    circuit_open_until timestamptz,
    last_status integer CHECK (last_status IS NULL OR last_status BETWEEN 100 AND 599),
    last_error text,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
INSERT INTO evidence.connector_rate_limits (connector) VALUES ('gdelt')
ON CONFLICT (connector) DO NOTHING;

CREATE TABLE evidence.gdelt_query_cache (
    query_hash bytea PRIMARY KEY CHECK (octet_length(query_hash) = 32),
    fetched_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    response_json jsonb NOT NULL CHECK (jsonb_typeof(response_json) = 'object'),
    CHECK (expires_at > fetched_at)
);
CREATE INDEX gdelt_query_cache_expiry_idx ON evidence.gdelt_query_cache (expires_at);

-- GDELT discoveries are discovery metadata ONLY — never verified evidence or claims.
CREATE TABLE evidence.gdelt_discoveries (
    url_sha256 bytea PRIMARY KEY CHECK (octet_length(url_sha256) = 32),
    url text NOT NULL CHECK (url ~ '^https://[^\s]+$' AND length(url) <= 2048),
    domain text NOT NULL CHECK (length(btrim(domain)) BETWEEN 1 AND 255),
    title text,
    seendate text,
    language text,
    sourcecountry text,
    source_id text REFERENCES evidence.source_registry (source_id) ON DELETE SET NULL,
    query_hash bytea,
    permitted_for_fetch boolean NOT NULL DEFAULT false,
    discovered_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX gdelt_discoveries_domain_idx ON evidence.gdelt_discoveries (domain, discovered_at DESC);

-- Aggregate humanitarian datasets from HDX stay strictly separate from incident claims.
CREATE TABLE evidence.hdx_datasets (
    dataset_id text PRIMARY KEY CHECK (length(btrim(dataset_id)) BETWEEN 1 AND 128),
    name text NOT NULL UNIQUE CHECK (length(btrim(name)) BETWEEN 1 AND 255),
    title text NOT NULL,
    organization_title text,
    license_id text,
    license_title text,
    license_url text,
    license_approved boolean NOT NULL DEFAULT false,
    metadata_modified timestamptz,
    query_tag text NOT NULL,
    caveats text,
    resources jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(resources) = 'array'),
    payload_sha256 bytea NOT NULL CHECK (octet_length(payload_sha256) = 32),
    source_id text REFERENCES evidence.source_registry (source_id) ON DELETE SET NULL,
    synced_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX hdx_datasets_query_idx ON evidence.hdx_datasets (query_tag, license_approved);

-- Read-only view highlighting syndicated duplicates across feeds while preserving source independence.
CREATE VIEW evidence.syndicated_documents AS
SELECT v.normalized_sha256,
       count(DISTINCT v.document_id) AS document_count,
       count(DISTINCT d.source_id) AS source_count,
       array_agg(DISTINCT d.source_id ORDER BY d.source_id) AS source_ids,
       array_agg(DISTINCT v.version_id) AS version_ids
FROM evidence.document_versions v
JOIN evidence.documents d USING (document_id)
WHERE v.normalized_sha256 IS NOT NULL
GROUP BY v.normalized_sha256
HAVING count(DISTINCT v.document_id) > 1;
