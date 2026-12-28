CREATE TABLE evidence.coarse_places (
    place_key text PRIMARY KEY CHECK (place_key ~ '^[a-z][a-z0-9-]{0,39}$'),
    label text NOT NULL CHECK (length(btrim(label)) BETWEEN 1 AND 80)
);

CREATE TABLE evidence.coarse_place_aliases (
    alias text PRIMARY KEY CHECK (length(alias) BETWEEN 1 AND 80),
    place_key text NOT NULL REFERENCES evidence.coarse_places (place_key)
);

CREATE TABLE evidence.incidents (
    incident_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    place_key text REFERENCES evidence.coarse_places (place_key),
    event_window daterange,
    merged_into uuid REFERENCES evidence.incidents (incident_id),
    CHECK (merged_into <> incident_id),
    CHECK (event_window IS NULL OR (
        NOT isempty(event_window) AND NOT lower_inf(event_window) AND NOT upper_inf(event_window)
        AND isfinite(lower(event_window)) AND isfinite(upper(event_window))
    ))
);
CREATE INDEX active_incident_place_idx ON evidence.incidents (place_key, incident_id) WHERE merged_into IS NULL;
CREATE INDEX active_incident_date_idx ON evidence.incidents USING gist (event_window) WHERE merged_into IS NULL;

CREATE TABLE evidence.match_decisions (
    decision_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    action text NOT NULL CHECK (action IN ('attach', 'create', 'reject', 'hold', 'merge', 'split', 'retract')),
    reviewer text NOT NULL CHECK (length(btrim(reviewer)) BETWEEN 1 AND 120),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 400),
    decided_at timestamptz NOT NULL DEFAULT now(),
    claim_id uuid,
    claim_revision integer,
    incident_id uuid REFERENCES evidence.incidents (incident_id),
    incident_revision integer CHECK (incident_revision > 0),
    new_incident_id uuid REFERENCES evidence.incidents (incident_id),
    new_incident_revision integer CHECK (new_incident_revision > 0),
    FOREIGN KEY (claim_id, claim_revision) REFERENCES evidence.claim_revisions (claim_id, revision) MATCH FULL,
    CHECK ((incident_id IS NULL) = (incident_revision IS NULL)),
    CHECK ((new_incident_id IS NULL) = (new_incident_revision IS NULL)),
    CHECK ((action IN ('merge', 'split')) = (new_incident_id IS NOT NULL)),
    CHECK ((action IN ('merge', 'split')) = (claim_id IS NULL)),
    CHECK (incident_id IS NOT NULL OR action = 'hold'),
    CHECK (new_incident_id <> incident_id)
);
CREATE INDEX match_decision_claim_idx ON evidence.match_decisions (claim_id, claim_revision, decision_id DESC);

CREATE TABLE evidence.incident_claims (
    membership_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id uuid NOT NULL REFERENCES evidence.incidents (incident_id),
    claim_id uuid NOT NULL,
    claim_revision integer NOT NULL,
    opened_by bigint NOT NULL REFERENCES evidence.match_decisions (decision_id),
    closed_by bigint REFERENCES evidence.match_decisions (decision_id),
    FOREIGN KEY (claim_id, claim_revision) REFERENCES evidence.claim_revisions (claim_id, revision),
    CHECK (closed_by > opened_by)
);
CREATE UNIQUE INDEX one_active_claim_membership ON evidence.incident_claims (claim_id) WHERE closed_by IS NULL;
CREATE INDEX active_incident_members_idx ON evidence.incident_claims (incident_id) WHERE closed_by IS NULL;

CREATE FUNCTION evidence.close_membership_once() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.closed_by IS NULL AND NEW.closed_by IS NOT NULL
            AND (NEW.membership_id, NEW.incident_id, NEW.claim_id, NEW.claim_revision, NEW.opened_by)
                = (OLD.membership_id, OLD.incident_id, OLD.claim_id, OLD.claim_revision, OLD.opened_by) THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'incident memberships can only be closed once' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER preserve_incident_membership BEFORE UPDATE OR DELETE ON evidence.incident_claims
FOR EACH ROW EXECUTE FUNCTION evidence.close_membership_once();

CREATE TABLE evidence.lineage_reviews (
    lineage_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    claim_id uuid NOT NULL,
    claim_revision integer NOT NULL,
    span_id uuid NOT NULL,
    origin_id uuid,
    dependency text NOT NULL CHECK (dependency IN (
        'original_reporting', 'wire', 'shared_statement', 'repost',
        'translation', 'interview', 'derived_dataset', 'circular', 'unknown'
    )),
    reviewer text NOT NULL CHECK (length(btrim(reviewer)) BETWEEN 1 AND 120),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 400),
    reviewed_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (claim_id, claim_revision, span_id)
        REFERENCES evidence.claim_evidence (claim_id, claim_revision, span_id),
    CHECK (origin_id IS NULL OR dependency NOT IN ('circular', 'unknown'))
);
CREATE INDEX lineage_reviews_latest_idx ON evidence.lineage_reviews (claim_id, claim_revision, span_id, lineage_id DESC);

CREATE TABLE evidence.incident_assessments (
    assessment_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id uuid NOT NULL REFERENCES evidence.incidents (incident_id),
    incident_revision integer NOT NULL CHECK (incident_revision > 0),
    claim_id uuid NOT NULL,
    claim_revision integer NOT NULL,
    reviewer text NOT NULL CHECK (length(btrim(reviewer)) BETWEEN 1 AND 120),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 400),
    reviewed_at timestamptz NOT NULL DEFAULT now(),
    result jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
    FOREIGN KEY (claim_id, claim_revision) REFERENCES evidence.claim_revisions (claim_id, revision)
);
CREATE INDEX incident_assessment_latest_idx ON evidence.incident_assessments (
    incident_id, incident_revision, claim_id, assessment_id DESC
);

CREATE TABLE evidence.attribution_reviews (
    attribution_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id uuid NOT NULL REFERENCES evidence.incidents (incident_id),
    incident_revision integer NOT NULL CHECK (incident_revision > 0),
    actor_label text NOT NULL CHECK (length(btrim(actor_label)) BETWEEN 1 AND 120),
    proposition text NOT NULL CHECK (length(btrim(proposition)) BETWEEN 1 AND 240),
    status text NOT NULL CHECK (status IN ('alleged', 'disputed', 'insufficient_evidence', 'independently_corroborated')),
    reviewer text NOT NULL CHECK (length(btrim(reviewer)) BETWEEN 1 AND 120),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 400),
    reviewed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE evidence.attribution_evidence (
    attribution_id bigint NOT NULL REFERENCES evidence.attribution_reviews (attribution_id),
    span_id uuid NOT NULL REFERENCES evidence.evidence_spans (span_id),
    origin_id uuid,
    relationship text NOT NULL CHECK (relationship IN ('supports', 'contradicts', 'context')),
    PRIMARY KEY (attribution_id, span_id)
);
CREATE INDEX attribution_review_latest_idx ON evidence.attribution_reviews (
    incident_id, incident_revision, actor_label, proposition, attribution_id DESC
);

CREATE VIEW evidence.current_incident_assessments AS
SELECT DISTINCT ON (a.incident_id, a.claim_id) a.* FROM evidence.incident_assessments a
JOIN evidence.incidents i ON (i.incident_id, i.revision) = (a.incident_id, a.incident_revision)
WHERE i.merged_into IS NULL
ORDER BY a.incident_id, a.claim_id, a.assessment_id DESC;

CREATE VIEW evidence.current_attribution_reviews AS
SELECT DISTINCT ON (a.incident_id, a.actor_label, a.proposition) a.* FROM evidence.attribution_reviews a
JOIN evidence.incidents i ON (i.incident_id, i.revision) = (a.incident_id, a.incident_revision)
WHERE i.merged_into IS NULL
ORDER BY a.incident_id, a.actor_label, a.proposition, a.attribution_id DESC;

CREATE TRIGGER immutable_match_decision BEFORE UPDATE OR DELETE ON evidence.match_decisions
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
CREATE TRIGGER immutable_lineage_review BEFORE UPDATE OR DELETE ON evidence.lineage_reviews
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
CREATE TRIGGER immutable_incident_assessment BEFORE UPDATE OR DELETE ON evidence.incident_assessments
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
CREATE TRIGGER immutable_attribution_review BEFORE UPDATE OR DELETE ON evidence.attribution_reviews
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
CREATE TRIGGER immutable_attribution_evidence BEFORE UPDATE OR DELETE ON evidence.attribution_evidence
FOR EACH ROW EXECUTE FUNCTION evidence.reject_version_update();
