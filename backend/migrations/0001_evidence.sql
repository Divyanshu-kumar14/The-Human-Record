CREATE TABLE evidence.policy_versions (
    version text PRIMARY KEY CHECK (btrim(version) <> ''),
    rules jsonb NOT NULL CHECK (jsonb_typeof(rules) = 'object'),
    effective_on date NOT NULL,
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    approved_by text CHECK (btrim(approved_by) <> ''),
    approved_at timestamptz,
    CHECK ((approved_by IS NULL) = (approved_at IS NULL))
);

CREATE TABLE evidence.source_registry (
    source_id text PRIMARY KEY CHECK (btrim(source_id) <> ''),
    organization text NOT NULL CHECK (btrim(organization) <> ''),
    connector_type text NOT NULL CHECK (connector_type IN ('fixture', 'manual', 'rss', 'api', 'page')),
    policy_version text NOT NULL REFERENCES evidence.policy_versions (version) ON DELETE RESTRICT,
    state text NOT NULL DEFAULT 'disabled' CHECK (state IN ('disabled', 'active', 'paused', 'retired')),
    approved_hosts text[] NOT NULL DEFAULT '{}',
    allowed_content_types text[] NOT NULL DEFAULT '{}',
    max_bytes integer CHECK (max_bytes > 0),
    min_poll_interval_seconds integer CHECK (min_poll_interval_seconds > 0),
    retention_class text NOT NULL DEFAULT 'none' CHECK (retention_class IN ('none', 'internal', 'restricted')),
    retention_days integer CHECK (retention_days > 0),
    permission_reference text,
    attribution_requirements text,
    archive_allowed boolean NOT NULL DEFAULT false,
    external_processing_allowed boolean NOT NULL DEFAULT false,
    public_citation_allowed boolean NOT NULL DEFAULT false,
    owner text NOT NULL CHECK (btrim(owner) <> ''),
    approved_by text,
    reviewed_at timestamptz,
    pause_reason text,
    CHECK (state <> 'paused' OR nullif(btrim(pause_reason), '') IS NOT NULL),
    CHECK (state <> 'active' OR connector_type = 'fixture' OR (
        nullif(btrim(approved_by), '') IS NOT NULL
        AND reviewed_at IS NOT NULL
        AND nullif(btrim(permission_reference), '') IS NOT NULL
        AND retention_days IS NOT NULL
        AND max_bytes IS NOT NULL
        AND cardinality(allowed_content_types) > 0
        AND (connector_type = 'manual' OR (
            cardinality(approved_hosts) > 0 AND min_poll_interval_seconds IS NOT NULL
        ))
    ))
);

CREATE TABLE evidence.documents (
    document_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id text NOT NULL REFERENCES evidence.source_registry (source_id) ON DELETE RESTRICT,
    canonical_reference text NOT NULL CHECK (btrim(canonical_reference) <> ''),
    original_reference text NOT NULL CHECK (btrim(original_reference) <> ''),
    origin_hint text,
    UNIQUE (source_id, canonical_reference)
);

CREATE TABLE evidence.document_versions (
    version_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid NOT NULL REFERENCES evidence.documents (document_id) ON DELETE RESTRICT,
    policy_version text NOT NULL REFERENCES evidence.policy_versions (version) ON DELETE RESTRICT,
    content_sha256 bytea NOT NULL CHECK (octet_length(content_sha256) = 32),
    normalized_sha256 bytea CHECK (octet_length(normalized_sha256) = 32),
    normalized_length integer CHECK (normalized_length >= 0),
    normalization_version text CHECK (btrim(normalization_version) <> ''),
    parser_version text NOT NULL CHECK (btrim(parser_version) <> ''),
    fetched_at timestamptz NOT NULL DEFAULT now(),
    published_on date CHECK (isfinite(published_on)),
    capture_status text NOT NULL CHECK (capture_status IN ('normalized', 'failed', 'quarantined')),
    UNIQUE (document_id, content_sha256),
    CHECK (
        (capture_status = 'normalized' AND num_nonnulls(
            normalized_sha256, normalized_length, normalization_version
        ) = 3)
        OR (capture_status <> 'normalized' AND num_nonnulls(
            normalized_sha256, normalized_length, normalization_version
        ) = 0)
    )
);

CREATE TABLE evidence.document_version_content (
    version_id uuid PRIMARY KEY REFERENCES evidence.document_versions (version_id) ON DELETE RESTRICT,
    normalized_text text,
    snapshot_reference text CHECK (btrim(snapshot_reference) <> ''),
    CHECK (normalized_text IS NOT NULL OR snapshot_reference IS NOT NULL)
);

CREATE TABLE evidence.evidence_spans (
    span_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id uuid NOT NULL REFERENCES evidence.document_versions (version_id) ON DELETE RESTRICT,
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    sensitivity text NOT NULL CHECK (sensitivity IN ('internal', 'restricted')),
    UNIQUE (version_id, start_offset, end_offset)
);

CREATE DOMAIN evidence.person_count AS numeric
CHECK (VALUE BETWEEN 0 AND 9223372036854775807 AND scale(VALUE) = 0);

CREATE TABLE evidence.claim_revisions (
    claim_id uuid NOT NULL DEFAULT gen_random_uuid(),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    previous_revision integer GENERATED ALWAYS AS (nullif(revision - 1, 0)) STORED,
    policy_version text NOT NULL REFERENCES evidence.policy_versions (version) ON DELETE RESTRICT,
    harm_type text NOT NULL CHECK (harm_type IN ('killed', 'injured', 'missing', 'displaced', 'other')),
    population text NOT NULL CHECK (population IN ('civilian', 'non_civilian', 'mixed', 'unspecified')),
    population_detail text,
    parent_claim_id uuid CHECK (parent_claim_id <> claim_id),
    parent_claim_revision integer,
    scope text NOT NULL CHECK (scope IN ('incident', 'aggregate', 'contextual', 'out_of_scope')),
    scope_detail text,
    value_kind text NOT NULL,
    unit text NOT NULL DEFAULT 'people' CHECK (unit = 'people'),
    lower_bound evidence.person_count,
    upper_bound evidence.person_count,
    approximate_value evidence.person_count,
    comparator text,
    qualifier text,
    original_expression text,
    reported_on date CHECK (isfinite(reported_on)),
    period_start date CHECK (isfinite(period_start)),
    period_end date CHECK (isfinite(period_end) AND (period_start IS NULL OR period_end >= period_start)),
    event_start date CHECK (isfinite(event_start)),
    event_end date CHECK (isfinite(event_end)),
    event_date_precision text NOT NULL DEFAULT 'unknown',
    event_date_note text,
    coarse_region text,
    PRIMARY KEY (claim_id, revision),
    FOREIGN KEY (claim_id, previous_revision)
        REFERENCES evidence.claim_revisions (claim_id, revision) ON DELETE RESTRICT,
    FOREIGN KEY (parent_claim_id, parent_claim_revision)
        REFERENCES evidence.claim_revisions (claim_id, revision) MATCH FULL ON DELETE RESTRICT,
    CHECK (
        (value_kind = 'not_reported' AND original_expression IS NULL)
        OR (value_kind <> 'not_reported' AND nullif(btrim(original_expression), '') IS NOT NULL)
    ),
    CHECK (value_kind <> 'none_reported' OR nullif(btrim(qualifier), '') IS NOT NULL),
    CHECK (CASE value_kind
        WHEN 'lower_bound' THEN (comparator IN ('gte', 'gt')) IS TRUE
        WHEN 'upper_bound' THEN (comparator IN ('lte', 'lt')) IS TRUE
        ELSE comparator IS NULL
    END),
    CHECK (CASE value_kind
        WHEN 'exact' THEN lower_bound IS NOT NULL AND upper_bound IS NOT NULL
            AND lower_bound = upper_bound AND approximate_value IS NULL
        WHEN 'lower_bound' THEN lower_bound IS NOT NULL AND upper_bound IS NULL AND approximate_value IS NULL
        WHEN 'upper_bound' THEN lower_bound IS NULL AND upper_bound IS NOT NULL AND approximate_value IS NULL
        WHEN 'range' THEN lower_bound IS NOT NULL AND upper_bound IS NOT NULL
            AND lower_bound <= upper_bound AND approximate_value IS NULL
        WHEN 'approximate' THEN lower_bound IS NULL AND upper_bound IS NULL AND approximate_value IS NOT NULL
        WHEN 'unquantified' THEN num_nonnulls(lower_bound, upper_bound, approximate_value) = 0
        WHEN 'none_reported' THEN num_nonnulls(lower_bound, upper_bound, approximate_value) = 0
        WHEN 'not_reported' THEN num_nonnulls(lower_bound, upper_bound, approximate_value) = 0
        ELSE false
    END),
    CHECK (CASE event_date_precision
        WHEN 'unknown' THEN event_start IS NULL AND event_end IS NULL
        WHEN 'day' THEN event_start IS NOT NULL AND event_end IS NOT NULL AND event_start = event_end
        WHEN 'range' THEN event_start IS NOT NULL AND event_end IS NOT NULL AND event_start <= event_end
        WHEN 'approximate' THEN event_start IS NOT NULL AND (event_end IS NULL OR event_start <= event_end)
        ELSE false
    END)
);

CREATE TABLE evidence.claim_evidence (
    claim_id uuid NOT NULL,
    claim_revision integer NOT NULL,
    span_id uuid NOT NULL REFERENCES evidence.evidence_spans (span_id) ON DELETE RESTRICT,
    relationship text NOT NULL CHECK (relationship IN ('supports', 'contradicts', 'context')),
    PRIMARY KEY (claim_id, claim_revision, span_id),
    FOREIGN KEY (claim_id, claim_revision)
        REFERENCES evidence.claim_revisions (claim_id, revision) ON DELETE RESTRICT
);

CREATE INDEX claim_evidence_span_idx ON evidence.claim_evidence (span_id);
CREATE INDEX claim_revisions_parent_idx ON evidence.claim_revisions (parent_claim_id, parent_claim_revision)
    WHERE parent_claim_id IS NOT NULL;

CREATE FUNCTION evidence.reject_version_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Create a new version instead of updating %', TG_TABLE_NAME USING ERRCODE = '23514';
END;
$$;

CREATE TRIGGER immutable_policy_version BEFORE UPDATE ON evidence.policy_versions
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
CREATE TRIGGER immutable_document_version BEFORE UPDATE ON evidence.document_versions
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
CREATE TRIGGER immutable_version_content BEFORE UPDATE ON evidence.document_version_content
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
CREATE TRIGGER immutable_span BEFORE UPDATE ON evidence.evidence_spans
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
CREATE TRIGGER immutable_claim_revision BEFORE UPDATE ON evidence.claim_revisions
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();

CREATE FUNCTION evidence.check_normalized_text() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.normalized_text IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM evidence.document_versions
        WHERE version_id = NEW.version_id
          AND normalized_length = char_length(NEW.normalized_text)
          AND normalized_sha256 = sha256(convert_to(NEW.normalized_text, 'UTF8'))
    ) THEN
        RAISE EXCEPTION 'Normalized text does not match the document version' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER valid_normalized_text BEFORE INSERT ON evidence.document_version_content
FOR EACH ROW EXECUTE FUNCTION evidence.check_normalized_text();

CREATE FUNCTION evidence.check_span_bounds() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM evidence.document_versions
        WHERE version_id = NEW.version_id AND normalized_length >= NEW.end_offset
    ) THEN
        RAISE EXCEPTION 'Evidence span is outside the normalized version' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER valid_span_bounds BEFORE INSERT ON evidence.evidence_spans
FOR EACH ROW EXECUTE FUNCTION evidence.check_span_bounds();
