-- Supabase deployment bootstrap (run as schema owner `postgres` AFTER applying migrations 0001..0011).
-- Idempotent. Does NOT contain or set any passwords.

-- 1. Lock down private schemas from Data API roles.
REVOKE ALL ON SCHEMA evidence FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON SCHEMA reader FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON ALL TABLES IN SCHEMA evidence FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA evidence FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA evidence FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON ALL TABLES IN SCHEMA reader FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA reader FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA reader FROM PUBLIC, anon, authenticated, service_role;

ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA evidence
    REVOKE ALL ON TABLES FROM PUBLIC, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA evidence
    REVOKE ALL ON SEQUENCES FROM PUBLIC, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA evidence
    REVOKE ALL ON FUNCTIONS FROM PUBLIC, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA reader
    REVOKE ALL ON TABLES FROM PUBLIC, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA reader
    REVOKE ALL ON SEQUENCES FROM PUBLIC, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA reader
    REVOKE ALL ON FUNCTIONS FROM PUBLIC, anon, authenticated, service_role;

-- 2. Create the four NOLOGIN least-privilege group roles matching backend/*/grants.sql.
DO $$
DECLARE
    grp text;
BEGIN
    FOREACH grp IN ARRAY ARRAY[
        'human_record_review',
        'human_record_reader',
        'human_record_extractor',
        'human_record_intake',
        'human_record_ingestion'
    ] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = grp) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', grp);
        END IF;
    END LOOP;
END;
$$;

-- 3. Create four dedicated login roles with NO password yet (fail-closed until operator sets
--    distinct random passwords out-of-band via ALTER ROLE ... PASSWORD '...').
DO $$
DECLARE
    pair record;
BEGIN
    FOR pair IN SELECT * FROM (VALUES
        ('thr_review_login', 'human_record_review'),
        ('thr_reader_login', 'human_record_reader'),
        ('thr_extractor_login', 'human_record_extractor'),
        ('thr_intake_login', 'human_record_intake'),
        ('thr_ingestion_login', 'human_record_ingestion')
    ) AS v(login_role, group_role) LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = pair.login_role) THEN
            EXECUTE format(
                'CREATE ROLE %I LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS',
                pair.login_role
            );
        END IF;
        EXECUTE format('GRANT %I TO %I', pair.group_role, pair.login_role);
    END LOOP;
END;
$$;

-- 4. Keep public publication paused until security and editorial readiness checks pass.
UPDATE evidence.publication_control SET paused = true, generation = gen_random_uuid()
WHERE NOT paused;
