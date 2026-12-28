CREATE SCHEMA reader;
REVOKE ALL ON SCHEMA reader FROM PUBLIC;

CREATE TABLE reader.records (
    public_id text PRIMARY KEY CHECK (public_id ~ '^r_[a-z0-9]{16}$'),
    revision integer NOT NULL CHECK (revision > 0),
    withdrawn boolean NOT NULL DEFAULT false,
    valid_until timestamptz NOT NULL,
    review_after timestamptz
);
CREATE TABLE reader.snapshots (
    public_id text NOT NULL REFERENCES reader.records,
    revision integer NOT NULL CHECK (revision > 0),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (public_id, revision)
);
CREATE TRIGGER immutable_public_snapshot BEFORE UPDATE OR DELETE ON reader.snapshots
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();

CREATE TABLE reader.methodology (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    payload jsonb NOT NULL
);
-- This view is the public service's only record access. Expiry is checked even if an outbox consumer is unavailable.
CREATE VIEW reader.current_records WITH (security_barrier = true) AS
SELECT r.public_id, r.revision, (r.withdrawn OR r.valid_until <= clock_timestamp()) AS withdrawn,
       CASE WHEN NOT r.withdrawn AND r.valid_until > clock_timestamp() THEN s.payload END AS payload
FROM reader.records r JOIN reader.snapshots s USING (public_id, revision);

CREATE TABLE evidence.publication_control (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    paused boolean NOT NULL DEFAULT false,
    generation uuid NOT NULL DEFAULT gen_random_uuid()
);
INSERT INTO evidence.publication_control DEFAULT VALUES;

CREATE TABLE evidence.publication_subjects (
    subject_kind text NOT NULL CHECK (subject_kind IN ('claim','incident')),
    subject_id uuid NOT NULL,
    public_id text NOT NULL UNIQUE REFERENCES reader.records,
    PRIMARY KEY (subject_kind,subject_id)
);
CREATE TABLE evidence.publication_dependencies (
    public_id text NOT NULL REFERENCES reader.records,
    kind text NOT NULL,
    reference text NOT NULL,
    PRIMARY KEY(public_id,kind,reference)
);
CREATE INDEX publication_dependency_lookup ON evidence.publication_dependencies(kind,reference);
CREATE TABLE evidence.publication_outbox (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id text NOT NULL REFERENCES reader.records,
    revision integer NOT NULL,
    action text NOT NULL CHECK (action IN ('publish','withdraw')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reconciled_at timestamptz
);
CREATE INDEX publication_outbox_pending ON evidence.publication_outbox(event_id) WHERE reconciled_at IS NULL;

-- The fence serializes publication with changes from ingestion, extraction and review.
-- A stale serializable transaction cannot acquire the changed fence row and publish.
CREATE FUNCTION evidence.revoke_publication_dependency() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    old_ref text;
    new_ref text;
BEGIN
    IF TG_TABLE_NAME = 'source_registry' AND TG_OP = 'UPDATE'
       AND to_jsonb(OLD)->'ingestion_generation' = to_jsonb(NEW)->'ingestion_generation' THEN RETURN NULL; END IF;
    IF TG_OP <> 'INSERT' THEN old_ref := to_jsonb(OLD)->>TG_ARGV[1]; END IF;
    IF TG_OP <> 'DELETE' THEN new_ref := to_jsonb(NEW)->>TG_ARGV[1]; END IF;
    UPDATE evidence.publication_control SET generation = gen_random_uuid();
    WITH revoked AS (
        UPDATE reader.records r SET withdrawn = true
        WHERE NOT r.withdrawn AND (TG_ARGV[0] = '*' OR EXISTS (
            SELECT 1 FROM evidence.publication_dependencies d WHERE d.public_id = r.public_id
            AND d.kind = TG_ARGV[0] AND d.reference IN (old_ref,new_ref)
        )) RETURNING r.public_id,r.revision
    )
    INSERT INTO evidence.publication_outbox(public_id,revision,action)
    SELECT public_id,revision,'withdraw' FROM revoked;
    IF TG_ARGV[0] = '*' THEN DELETE FROM reader.methodology; END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION evidence.revoke_publication_dependency() FROM PUBLIC;

-- Limit invalidation to records referencing the changed dependency.
DO $$
DECLARE
    dep record;
BEGIN
    FOR dep IN SELECT * FROM (VALUES
        ('claim_revisions','claim','claim_id'), ('claim_evidence','claim','claim_id'),
        ('extraction_candidates','claim','claim_id'), ('review_decisions','claim','claim_id'),
        ('review_flags','claim','claim_id'), ('match_decisions','claim','claim_id'),
        ('lineage_reviews','claim','claim_id'), ('incident_claims','claim','claim_id'),
        ('incident_claims','incident','incident_id'), ('incidents','incident','incident_id'),
        ('incident_assessments','incident','incident_id'), ('attribution_reviews','incident','incident_id'),
        ('attribution_evidence','attribution','attribution_id'), ('coarse_places','place','place_key'),
        ('review_principals','principal','actor_id'), ('documents','document','document_id'),
        ('source_registry','source','source_id'), ('document_version_content','version','version_id'),
        ('ingestion_observations','version','version_id'), ('review_policy','*','singleton')
    ) AS v(table_name,kind,column_name)
    LOOP
        EXECUTE format('CREATE TRIGGER %I AFTER INSERT OR UPDATE OR DELETE ON evidence.%I
            FOR EACH ROW EXECUTE FUNCTION evidence.revoke_publication_dependency(%L,%L)',
            'publication_' || dep.column_name, dep.table_name, dep.kind, dep.column_name);
    END LOOP;
END;
$$;

ALTER TABLE evidence.review_receipts DROP CONSTRAINT review_receipts_role_check;
ALTER TABLE evidence.review_receipts ADD CHECK (role IN ('reviewer','publisher','administrator'));
