-- Phase 2: licensing/redistribution metadata, document language, and AI token usage accounting.

ALTER TABLE evidence.source_registry
    ADD COLUMN license_spdx text CHECK (license_spdx IS NULL OR length(btrim(license_spdx)) BETWEEN 1 AND 80),
    ADD COLUMN redistribution_allowed boolean NOT NULL DEFAULT false,
    ADD COLUMN quotation_allowed boolean NOT NULL DEFAULT false,
    ADD COLUMN api_endpoint text CHECK (
        api_endpoint IS NULL OR (api_endpoint ~ '^https://[^\s]+$' AND length(api_endpoint) <= 512)
    );

ALTER TABLE evidence.document_versions
    ADD COLUMN language text NOT NULL DEFAULT 'en'
        CHECK (language ~ '^[a-z]{2,3}(-[a-z0-9]{2,8})*$');

ALTER TABLE evidence.extraction_attempts
    ADD COLUMN provider text CHECK (provider IS NULL OR length(btrim(provider)) BETWEEN 1 AND 40),
    ADD COLUMN model text CHECK (model IS NULL OR length(btrim(model)) BETWEEN 1 AND 80),
    ADD COLUMN input_tokens integer CHECK (input_tokens IS NULL OR input_tokens >= 0),
    ADD COLUMN output_tokens integer CHECK (output_tokens IS NULL OR output_tokens >= 0),
    ADD COLUMN cached_tokens integer CHECK (cached_tokens IS NULL OR cached_tokens >= 0),
    ADD COLUMN actual_microusd integer CHECK (actual_microusd IS NULL OR actual_microusd >= 0),
    ADD COLUMN http_status integer CHECK (http_status IS NULL OR http_status BETWEEN 100 AND 599);

CREATE INDEX IF NOT EXISTS document_versions_language_idx ON evidence.document_versions (language);
CREATE INDEX IF NOT EXISTS jobs_dead_kind_idx ON evidence.jobs (kind, job_id) WHERE state = 'dead';
