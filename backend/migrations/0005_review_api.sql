CREATE TABLE evidence.review_principals (
    actor_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    subject text NOT NULL UNIQUE CHECK (length(subject) BETWEEN 1 AND 255),
    roles text[] NOT NULL CHECK (roles <@ ARRAY['worker','reviewer','publisher','administrator']::text[]
        AND array_position(roles, NULL) IS NULL),
    grant_version uuid NOT NULL DEFAULT gen_random_uuid(),
    expires_at timestamptz NOT NULL
);

CREATE FUNCTION evidence.rotate_review_grant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.grant_version := gen_random_uuid();
    IF NEW.subject <> OLD.subject OR NEW.actor_id <> OLD.actor_id THEN
        RAISE EXCEPTION 'Review identity is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER rotate_review_grant BEFORE UPDATE ON evidence.review_principals
    FOR EACH ROW EXECUTE FUNCTION evidence.rotate_review_grant();

CREATE TABLE evidence.review_policy (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    version text NOT NULL REFERENCES evidence.policy_versions (version),
    generation uuid NOT NULL DEFAULT gen_random_uuid()
);

CREATE FUNCTION evidence.rotate_review_policy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.generation := gen_random_uuid();
    RETURN NEW;
END;
$$;
CREATE TRIGGER rotate_review_policy BEFORE UPDATE ON evidence.review_policy
    FOR EACH ROW EXECUTE FUNCTION evidence.rotate_review_policy();

CREATE TABLE evidence.review_flags (
    flag_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id uuid NOT NULL,
    claim_revision integer NOT NULL,
    kind text NOT NULL CHECK (kind IN ('safety','source_change','correction')),
    resolved_at timestamptz,
    FOREIGN KEY (claim_id, claim_revision) REFERENCES evidence.claim_revisions (claim_id, revision)
);
CREATE INDEX open_review_flags ON evidence.review_flags (claim_id) WHERE resolved_at IS NULL;

CREATE TABLE evidence.review_decisions (
    decision_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id uuid NOT NULL,
    claim_revision integer NOT NULL,
    actor_id uuid NOT NULL REFERENCES evidence.review_principals (actor_id),
    grant_version uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('approve','second_approve','reject','hold','request_second')),
    input_hash text NOT NULL,
    preview_hash text NOT NULL,
    policy_version text NOT NULL REFERENCES evidence.policy_versions (version),
    policy_generation uuid NOT NULL,
    input_refs jsonb NOT NULL,
    reason text NOT NULL,
    next_action text CHECK (next_action IN ('check_source','compare_evidence','resolve_safety','reassess','second_review')),
    CHECK ((action IN ('hold','request_second')) = (next_action IS NOT NULL)),
    reviewed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    sequence bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    FOREIGN KEY (claim_id, claim_revision) REFERENCES evidence.claim_revisions (claim_id, revision)
);
CREATE INDEX review_decision_history ON evidence.review_decisions (claim_id, sequence DESC);

CREATE TABLE evidence.review_receipts (
    actor_id uuid NOT NULL REFERENCES evidence.review_principals (actor_id),
    idempotency_key uuid NOT NULL,
    request_hash text NOT NULL,
    role text NOT NULL CHECK (role IN ('reviewer','administrator')),
    result jsonb NOT NULL,
    PRIMARY KEY (actor_id, idempotency_key)
);

CREATE TABLE evidence.review_audit (
    event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_id uuid REFERENCES evidence.review_principals (actor_id),
    role text,
    action text NOT NULL,
    reason text NOT NULL,
    entity_id uuid,
    before_ref jsonb,
    after_ref jsonb,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TRIGGER immutable_review_decision BEFORE UPDATE OR DELETE ON evidence.review_decisions
    FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
CREATE TRIGGER immutable_review_receipt BEFORE UPDATE OR DELETE ON evidence.review_receipts
    FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
CREATE TRIGGER immutable_review_audit BEFORE UPDATE OR DELETE ON evidence.review_audit
    FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();

CREATE VIEW evidence.latest_claim_revisions AS
SELECT DISTINCT ON (claim_id) * FROM evidence.claim_revisions ORDER BY claim_id, revision DESC;

CREATE VIEW evidence.review_evidence AS
SELECT e.claim_id, e.claim_revision, e.span_id, e.relationship, s.version_id, s.sensitivity,
    s.start_offset, s.end_offset, v.document_id, v.policy_version AS captured_policy,
    d.latest_version_id, d.ingestion_revision, d.citation_unavailable,
    r.source_id, r.policy_version AS source_policy, r.ingestion_generation, r.state AS source_state,
    r.public_citation_allowed, r.retention_class, o.policy_version AS screened_policy, o.screening, o.screened_at, r.retention_days,
    lineage.lineage_id, (p.normalized_text IS NOT NULL AND p.snapshot_reference IS NULL) AS content_available,
    coalesce(d.latest_version_id = s.version_id AND NOT d.citation_unavailable
        AND r.state = 'active' AND r.public_citation_allowed AND r.policy_version = v.policy_version
        AND s.sensitivity = 'internal' AND o.screening = 'screened' AND o.policy_version = v.policy_version
        AND p.normalized_text IS NOT NULL AND p.snapshot_reference IS NULL AND r.retention_class = 'internal'
        AND o.screened_at > clock_timestamp() - make_interval(days => r.retention_days), false) AS eligible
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
