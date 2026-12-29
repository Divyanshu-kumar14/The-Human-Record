-- Multi-worker server-managed browser sessions, login/MFA state, revocation denylist,
-- atomic rate limiting, and search_path hardening for existing trigger functions.

CREATE TABLE evidence.review_sessions (
    session_hash bytea PRIMARY KEY CHECK (octet_length(session_hash) = 32),
    actor_id uuid NOT NULL REFERENCES evidence.review_principals (actor_id),
    subject text NOT NULL CHECK (length(subject) BETWEEN 1 AND 255),
    auth_session_id uuid,
    token_ciphertext bytea NOT NULL CHECK (octet_length(token_ciphertext) >= 29),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    CHECK (expires_at > created_at AND expires_at <= created_at + interval '905 seconds')
);
CREATE INDEX review_sessions_active_expiry ON evidence.review_sessions (expires_at)
    WHERE revoked_at IS NULL;
CREATE INDEX review_sessions_auth_session ON evidence.review_sessions (auth_session_id)
    WHERE auth_session_id IS NOT NULL AND revoked_at IS NULL;

CREATE TABLE evidence.review_login_state (
    state_hash bytea PRIMARY KEY CHECK (octet_length(state_hash) = 32),
    kind text NOT NULL CHECK (kind IN ('oauth', 'login', 'mfa', 'enroll')),
    csrf_hash bytea NOT NULL CHECK (octet_length(csrf_hash) = 32),
    payload_ciphertext bytea NOT NULL CHECK (octet_length(payload_ciphertext) >= 29),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 10),
    consumed_at timestamptz,
    CHECK (expires_at > created_at AND expires_at <= created_at + interval '15 minutes')
);
CREATE INDEX review_login_state_expiry ON evidence.review_login_state (expires_at);

CREATE TABLE evidence.review_revoked_sessions (
    auth_session_id uuid PRIMARY KEY,
    subject text CHECK (subject IS NULL OR length(subject) BETWEEN 1 AND 255),
    revoked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 80)
);
CREATE INDEX review_revoked_sessions_revoked_at ON evidence.review_revoked_sessions (revoked_at);

CREATE TABLE evidence.review_auth_rate_limits (
    bucket_key bytea PRIMARY KEY CHECK (octet_length(bucket_key) = 32),
    window_start timestamptz NOT NULL,
    attempts integer NOT NULL CHECK (attempts > 0)
);
CREATE INDEX review_auth_rate_limits_window ON evidence.review_auth_rate_limits (window_start);

-- Close stale-aal2, factor-unenroll, ban, delete, and not_after gaps against Supabase auth tables.
-- Installed conditionally so vanilla PostgreSQL 17 test clusters run the same migration sequence.
DO $$
BEGIN
    IF to_regclass('auth.sessions') IS NOT NULL
       AND to_regclass('auth.users') IS NOT NULL
       AND to_regclass('auth.mfa_factors') IS NOT NULL THEN
        EXECUTE $fn$
            CREATE OR REPLACE FUNCTION evidence.supabase_session_active(p_user_id uuid, p_session_id uuid)
            RETURNS boolean
            LANGUAGE sql
            STABLE
            SECURITY DEFINER
            SET search_path = pg_catalog
            AS $body$
                SELECT EXISTS (
                    SELECT 1
                    FROM auth.sessions s
                    JOIN auth.users u ON u.id = s.user_id
                    JOIN auth.mfa_factors f ON f.id = s.factor_id AND f.user_id = s.user_id
                    WHERE s.id = p_session_id
                      AND s.user_id = p_user_id
                      AND s.aal::text = 'aal2'
                      AND (s.not_after IS NULL OR s.not_after > clock_timestamp())
                      AND s.factor_id IS NOT NULL
                      AND f.factor_type::text = 'totp'
                      AND f.status::text = 'verified'
                      AND u.deleted_at IS NULL
                      AND (u.banned_until IS NULL OR u.banned_until <= clock_timestamp())
                );
            $body$;
        $fn$;
        REVOKE ALL ON FUNCTION evidence.supabase_session_active(uuid, uuid) FROM PUBLIC;
    END IF;
END;
$$;

-- Harden search_path on trigger functions defined in earlier immutable migrations.
ALTER FUNCTION evidence.reject_version_update() SET search_path = pg_catalog;
ALTER FUNCTION evidence.check_normalized_text() SET search_path = pg_catalog;
ALTER FUNCTION evidence.check_span_bounds() SET search_path = pg_catalog;
ALTER FUNCTION evidence.bump_ingestion_generation() SET search_path = pg_catalog;
ALTER FUNCTION evidence.queue_source_policy_review() SET search_path = pg_catalog;
ALTER FUNCTION evidence.close_membership_once() SET search_path = pg_catalog;
ALTER FUNCTION evidence.rotate_review_grant() SET search_path = pg_catalog;
ALTER FUNCTION evidence.rotate_review_policy() SET search_path = pg_catalog;
ALTER FUNCTION evidence.record_source_policy() SET search_path = pg_catalog;
ALTER FUNCTION evidence.link_source_followup() SET search_path = pg_catalog;
