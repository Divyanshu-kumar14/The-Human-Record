ALTER TABLE evidence.review_principals DROP CONSTRAINT review_principals_roles_check;
ALTER TABLE evidence.review_principals ADD CHECK (
    roles <@ ARRAY['worker','reviewer','publisher','administrator','moderator']::text[]
    AND array_position(roles, NULL) IS NULL
);
ALTER TABLE evidence.review_receipts DROP CONSTRAINT review_receipts_role_check;
ALTER TABLE evidence.review_receipts ADD CHECK (role IN ('reviewer','administrator','publisher','moderator'));
ALTER TABLE reader.records ADD COLUMN correction_review_required boolean NOT NULL DEFAULT false;

CREATE TABLE evidence.corrections (
    reference uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    retry_key uuid NOT NULL UNIQUE,
    public_id text NOT NULL CHECK (public_id ~ '^r_[a-z0-9]{16}$'),
    description text CHECK (length(description) BETWEEN 10 AND 800 AND description !~ '[<>]'),
    urgent boolean NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    acknowledged_at timestamptz,
    withheld_revision integer,
    closed_at timestamptz,
    disposition text CHECK (disposition IN ('duplicate','no_change','corrected','withdrawn'))
);
CREATE INDEX corrections_queue ON evidence.corrections
    (urgent, (acknowledged_at IS NOT NULL), received_at, reference) WHERE closed_at IS NULL;
CREATE INDEX corrections_withheld ON evidence.corrections (public_id) WHERE withheld_revision IS NOT NULL AND closed_at IS NULL;
CREATE TABLE evidence.correction_limits (
    urgent boolean PRIMARY KEY,
    bucket timestamptz NOT NULL,
    attempts integer NOT NULL
);

CREATE FUNCTION evidence.correction_staffed() RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT count(*) FILTER (WHERE roles @> ARRAY['moderator']) >= 2
       AND count(*) FILTER (WHERE roles @> ARRAY['reviewer']) >= 2
    FROM evidence.review_principals WHERE expires_at > clock_timestamp();
$$;

CREATE FUNCTION evidence.submit_correction(retry uuid, record text, message text, privacy boolean)
RETURNS TABLE(status integer, reference uuid)
LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    prior evidence.corrections%ROWTYPE;
    current_bucket timestamptz := date_trunc('minute', clock_timestamp());
BEGIN
    IF NOT evidence.correction_staffed() THEN
        RETURN QUERY SELECT 503, NULL::uuid;
        RETURN;
    END IF;
    INSERT INTO evidence.correction_limits AS limits VALUES (privacy, current_bucket, 1)
    ON CONFLICT (urgent) DO UPDATE SET bucket=excluded.bucket,
        attempts=CASE WHEN limits.bucket=excluded.bucket THEN limits.attempts+1 ELSE 1 END
    WHERE limits.bucket < excluded.bucket
       OR (limits.bucket=excluded.bucket AND limits.attempts < CASE WHEN privacy THEN 10 ELSE 20 END);
    IF NOT FOUND THEN
        RETURN QUERY SELECT 429, NULL::uuid;
        RETURN;
    END IF;
    INSERT INTO evidence.corrections AS corrections (retry_key, public_id, description, urgent)
    VALUES (retry, record, message, privacy)
    ON CONFLICT (retry_key) DO NOTHING RETURNING corrections.* INTO prior;
    IF NOT FOUND THEN
        SELECT c.* INTO prior FROM evidence.corrections c WHERE c.retry_key=retry;
    END IF;
    IF prior.public_id=record AND prior.description=message AND prior.urgent=privacy THEN
        RETURN QUERY SELECT 202, prior.reference;
    ELSE
        RETURN QUERY SELECT 409, NULL::uuid;
    END IF;
END;
$$;
REVOKE ALL ON FUNCTION evidence.correction_staffed(), evidence.submit_correction(uuid,text,text,boolean) FROM PUBLIC;
