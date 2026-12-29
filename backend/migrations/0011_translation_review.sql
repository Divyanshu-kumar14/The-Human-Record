-- The staged renditions are for private evaluation and cannot supply a claim.
CREATE TABLE evidence.translation_pairs (
    pair_id uuid PRIMARY KEY,
    source_id text NOT NULL REFERENCES evidence.source_registry,
    source_generation bigint NOT NULL,
    source_language text NOT NULL CHECK (source_language IN ('es','fr')),
    original_span_id uuid NOT NULL REFERENCES evidence.evidence_spans,
    translated_span_id uuid NOT NULL REFERENCES evidence.evidence_spans,
    uncertainty text NOT NULL CHECK (uncertainty IN ('none','wording','name','scope','multiple')),
    expires_at timestamptz NOT NULL,
    CHECK (original_span_id <> translated_span_id),
    UNIQUE (original_span_id, translated_span_id)
);
CREATE TRIGGER immutable_translation_pair BEFORE UPDATE OR DELETE ON evidence.translation_pairs
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();

CREATE TABLE evidence.translation_transliterations (
    pair_id uuid PRIMARY KEY REFERENCES evidence.translation_pairs,
    transliteration text NOT NULL CHECK (char_length(transliteration) BETWEEN 1 AND 240)
);
CREATE TRIGGER immutable_translation_transliteration BEFORE UPDATE ON evidence.translation_transliterations
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();

CREATE VIEW evidence.current_translation_pairs WITH (security_barrier = true) AS
SELECT t.*, n.transliteration FROM evidence.translation_pairs t
JOIN evidence.source_registry s USING (source_id)
LEFT JOIN evidence.translation_transliterations n USING (pair_id)
WHERE s.connector_type='fixture' AND s.state='active' AND s.retention_class='internal'
    AND s.ingestion_generation=t.source_generation AND t.expires_at>clock_timestamp()
    AND (s.permission_expires_at IS NULL OR s.permission_expires_at>clock_timestamp());

CREATE TABLE evidence.translation_qualifications (
    qualification_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_id uuid NOT NULL REFERENCES evidence.review_principals,
    grant_version uuid NOT NULL,
    source_language text NOT NULL CHECK (source_language IN ('es','fr')),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz
);
CREATE UNIQUE INDEX translation_one_current_qualification
ON evidence.translation_qualifications(actor_id, source_language) WHERE revoked_at IS NULL;

CREATE TABLE evidence.translation_reviews (
    review_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    pair_id uuid NOT NULL REFERENCES evidence.translation_pairs,
    actor_id uuid NOT NULL REFERENCES evidence.review_principals,
    qualification_id uuid NOT NULL REFERENCES evidence.translation_qualifications,
    rubric jsonb NOT NULL CHECK (jsonb_typeof(rubric) = 'object'),
    outcome text NOT NULL CHECK (outcome IN ('pass','hold')),
    reviewed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (pair_id, actor_id)
);
CREATE TRIGGER immutable_translation_review BEFORE UPDATE OR DELETE ON evidence.translation_reviews
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();

CREATE FUNCTION evidence.reject_translation_claim() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM evidence.evidence_spans s JOIN evidence.document_versions v USING (version_id)
        WHERE s.span_id=NEW.span_id AND v.parser_version='translation-review-1'
    ) THEN
        RAISE EXCEPTION 'Translation rehearsal spans cannot enter the claim pipeline' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION evidence.reject_translation_claim() FROM PUBLIC;
CREATE TRIGGER translation_spans_private BEFORE INSERT OR UPDATE ON evidence.claim_evidence
FOR EACH ROW EXECUTE FUNCTION evidence.reject_translation_claim();
