ALTER TABLE evidence.source_registry ADD COLUMN permission_expires_at timestamptz;

CREATE TABLE evidence.source_policy_history (
    source_id text NOT NULL REFERENCES evidence.source_registry ON DELETE RESTRICT,
    generation bigint NOT NULL,
    policy_version text NOT NULL REFERENCES evidence.policy_versions (version),
    settings jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (source_id, generation)
);
INSERT INTO evidence.source_policy_history (source_id, generation, policy_version, settings)
SELECT source_id, ingestion_generation, policy_version, to_jsonb(s) - 'next_poll_at'
FROM evidence.source_registry s;

CREATE FUNCTION evidence.record_source_policy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.ingestion_generation = NEW.ingestion_generation THEN RETURN NULL; END IF;
    INSERT INTO evidence.source_policy_history (source_id, generation, policy_version, settings)
    VALUES (NEW.source_id, NEW.ingestion_generation, NEW.policy_version, to_jsonb(NEW) - 'next_poll_at');
    RETURN NULL;
END;
$$;
CREATE TRIGGER source_policy_history AFTER INSERT OR UPDATE ON evidence.source_registry
FOR EACH ROW EXECUTE FUNCTION evidence.record_source_policy();
CREATE TRIGGER immutable_source_policy_history BEFORE UPDATE OR DELETE ON evidence.source_policy_history
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();

-- Watches are explicitly approved for a captured version and source generation.
CREATE TABLE evidence.citation_monitors (
    document_id uuid PRIMARY KEY REFERENCES evidence.documents ON DELETE RESTRICT,
    version_id uuid NOT NULL REFERENCES evidence.document_versions ON DELETE RESTRICT,
    generation bigint NOT NULL,
    url text NOT NULL,
    next_check_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    checked_at timestamptz,
    outcome text NOT NULL DEFAULT 'pending',
    token uuid NOT NULL DEFAULT gen_random_uuid()
);
CREATE INDEX citation_monitors_due ON evidence.citation_monitors (next_check_at, document_id);

CREATE VIEW evidence.operator_source_health AS
SELECT s.source_id, s.organization, s.owner, s.connector_type, s.state, s.policy_version,
       s.ingestion_generation, s.reviewed_at, s.permission_expires_at, s.retention_class,
       s.retention_days, s.public_citation_allowed, s.external_processing_allowed,
       h.outcome AS feed_health, h.observed_at AS feed_health_changed_at,
       coalesce(d.documents, 0) AS documents, coalesce(d.unavailable, 0) AS unavailable_documents,
       coalesce(d.monitored, 0) AS monitored_documents,
       coalesce(d.versions, 0) AS captured_versions,
       coalesce(d.uncertain, 0) AS unchecked_or_unhealthy_documents,
       coalesce(d.unmonitored_links, 0) AS unmonitored_public_links,
       coalesce(j.pending, 0) AS pending_followups
FROM evidence.source_registry s
LEFT JOIN evidence.source_ingestion_health h USING (source_id)
LEFT JOIN LATERAL (
    SELECT count(*) AS documents, count(*) FILTER (WHERE doc.citation_unavailable) AS unavailable,
           count(*) FILTER (WHERE m.generation=s.ingestion_generation AND m.version_id=doc.latest_version_id
                AND m.url=doc.original_reference AND s.state='active'
                AND s.permission_expires_at > clock_timestamp()) AS monitored,
           count(*) FILTER (WHERE m.document_id IS NULL OR m.outcome <> 'available' OR m.generation<>s.ingestion_generation
                OR m.version_id IS DISTINCT FROM doc.latest_version_id OR m.url<>doc.original_reference
                OR s.state<>'active' OR s.permission_expires_at IS NULL
                OR s.permission_expires_at <= clock_timestamp()
                OR m.next_check_at <= clock_timestamp()) AS uncertain,
           count(*) FILTER (WHERE p.public_url IS NOT NULL AND
                (m.url IS DISTINCT FROM p.public_url OR m.generation IS DISTINCT FROM s.ingestion_generation
                 OR m.version_id IS DISTINCT FROM doc.latest_version_id
                 OR s.state<>'active' OR s.permission_expires_at IS NULL
                 OR s.permission_expires_at<=clock_timestamp())) AS unmonitored_links,
           sum((SELECT count(*) FROM evidence.document_versions v WHERE v.document_id=doc.document_id)) AS versions
    FROM evidence.documents doc LEFT JOIN evidence.citation_monitors m USING (document_id)
    LEFT JOIN LATERAL (
        SELECT policy.rules->'publication'->'citations'->(doc.latest_version_id::text)->>'public_url' AS public_url
        FROM evidence.review_policy rp JOIN evidence.policy_versions policy USING(version)
    ) p ON true
    WHERE doc.source_id=s.source_id
) d ON true
LEFT JOIN LATERAL (
    SELECT count(*) AS pending FROM evidence.jobs j WHERE j.source_id=s.source_id
        AND j.kind IN ('review_document','review_source') AND j.state='pending'
) j ON true;

CREATE VIEW evidence.operator_source_followups AS
SELECT j.job_id, j.source_id, coalesce(p.settings->>'owner', s.owner) AS owner,
       j.kind, j.reason, j.version_id, j.generation, j.enqueued_at, j.state,
       v.document_id
FROM evidence.jobs j JOIN evidence.source_registry s USING (source_id)
LEFT JOIN evidence.source_policy_history p ON (p.source_id,p.generation)=(j.source_id,j.generation)
LEFT JOIN evidence.document_versions v ON v.version_id=j.version_id
WHERE j.kind IN ('review_document','review_source');

CREATE OR REPLACE VIEW evidence.review_evidence AS
SELECT e.claim_id, e.claim_revision, e.span_id, e.relationship, s.version_id, s.sensitivity,
    s.start_offset, s.end_offset, v.document_id, v.policy_version AS captured_policy,
    d.latest_version_id, d.ingestion_revision, d.citation_unavailable,
    r.source_id, r.policy_version AS source_policy, r.ingestion_generation, r.state AS source_state,
    r.public_citation_allowed, r.retention_class, o.policy_version AS screened_policy, o.screening, o.screened_at, r.retention_days,
    lineage.lineage_id, (p.normalized_text IS NOT NULL AND p.snapshot_reference IS NULL) AS content_available,
    coalesce(d.latest_version_id = s.version_id AND NOT d.citation_unavailable
        AND r.state = 'active' AND (r.permission_expires_at IS NULL OR r.permission_expires_at > clock_timestamp())
        AND r.public_citation_allowed AND r.policy_version = v.policy_version
        AND s.sensitivity = 'internal' AND o.screening = 'screened' AND o.policy_version = v.policy_version
        AND p.normalized_text IS NOT NULL AND p.snapshot_reference IS NULL AND r.retention_class = 'internal'
        AND o.screened_at > clock_timestamp() - make_interval(days => r.retention_days), false) AS eligible, r.permission_expires_at
FROM evidence.claim_evidence e
JOIN evidence.evidence_spans s USING (span_id)
JOIN evidence.document_versions v USING (version_id)
JOIN evidence.documents d USING (document_id)
JOIN evidence.source_registry r USING (source_id)
LEFT JOIN evidence.ingestion_observations o ON (o.version_id, o.generation) = (s.version_id, r.ingestion_generation)
LEFT JOIN evidence.document_version_content p ON p.version_id = s.version_id
LEFT JOIN LATERAL (
    SELECT lineage_id FROM evidence.lineage_reviews l
    WHERE (l.claim_id,l.claim_revision,l.span_id) = (e.claim_id,e.claim_revision,e.span_id)
    ORDER BY lineage_id DESC LIMIT 1
) lineage ON true;

CREATE OR REPLACE FUNCTION evidence.screened_extraction_input(job bigint, for_manual boolean)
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
      AND s.state = 'active' AND (s.permission_expires_at IS NULL OR s.permission_expires_at > clock_timestamp())
      AND s.retention_class = 'internal' AND o.screening = 'screened'
      AND s.policy_version = o.policy_version AND o.policy_version = v.policy_version
      AND NOT d.citation_unavailable AND p.normalized_text IS NOT NULL AND p.snapshot_reference IS NULL
      AND o.screened_at > clock_timestamp() - make_interval(days => s.retention_days)
    FOR SHARE OF s, d, p;
$$;


-- Persist the exact claim/evidence revisions present when a change was queued.
CREATE TABLE evidence.source_followup_claims (
    job_id bigint NOT NULL REFERENCES evidence.jobs ON DELETE RESTRICT,
    claim_id uuid NOT NULL,
    claim_revision integer NOT NULL,
    version_id uuid NOT NULL REFERENCES evidence.document_versions ON DELETE RESTRICT,
    PRIMARY KEY (job_id, claim_id, claim_revision, version_id),
    FOREIGN KEY (claim_id, claim_revision) REFERENCES evidence.claim_revisions (claim_id, revision)
);
CREATE INDEX source_followup_claims_claim ON evidence.source_followup_claims (claim_id, job_id);

CREATE FUNCTION evidence.link_source_followup() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind NOT IN ('review_source','review_document') THEN RETURN NULL; END IF;
    INSERT INTO evidence.source_followup_claims
    SELECT DISTINCT NEW.job_id,e.claim_id,e.claim_revision,v.version_id
    FROM evidence.documents d JOIN evidence.document_versions v USING(document_id)
    JOIN evidence.evidence_spans s USING(version_id) JOIN evidence.claim_evidence e USING(span_id)
    WHERE d.source_id=NEW.source_id AND (NEW.version_id IS NULL OR d.document_id=(
        SELECT document_id FROM evidence.document_versions WHERE version_id=NEW.version_id));
    RETURN NULL;
END;
$$;
CREATE TRIGGER link_source_followup AFTER INSERT ON evidence.jobs
FOR EACH ROW EXECUTE FUNCTION evidence.link_source_followup();
CREATE TRIGGER immutable_source_followup_claims BEFORE UPDATE OR DELETE ON evidence.source_followup_claims
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();

-- Earlier followups are linked from surviving evidence; their original affected set is unknown.
INSERT INTO evidence.source_followup_claims
SELECT DISTINCT j.job_id,e.claim_id,e.claim_revision,v.version_id
FROM evidence.operator_source_followups j
JOIN evidence.documents d ON d.source_id=j.source_id AND (j.document_id IS NULL OR d.document_id=j.document_id)
JOIN evidence.document_versions v ON v.document_id=d.document_id
JOIN evidence.evidence_spans s ON s.version_id=v.version_id JOIN evidence.claim_evidence e USING(span_id);

CREATE VIEW evidence.operator_citation_health AS
SELECT d.source_id,d.document_id,d.latest_version_id,d.citation_unavailable,
       m.version_id AS monitored_version,m.generation AS monitored_generation,
       m.checked_at,m.next_check_at,m.outcome,
       coalesce(m.generation=s.ingestion_generation AND m.version_id=d.latest_version_id
          AND m.url=d.original_reference AND s.state='active'
          AND s.permission_expires_at>clock_timestamp(),false) AS active_monitor
FROM evidence.documents d JOIN evidence.source_registry s USING(source_id)
LEFT JOIN evidence.citation_monitors m USING(document_id);
