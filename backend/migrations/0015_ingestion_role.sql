-- Dedicated least-privilege NOLOGIN group role for the scheduled ingestion worker.
-- Does NOT create a LOGIN role or set any password (provision thr_ingestion_login out-of-band).

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'human_record_ingestion') THEN
        CREATE ROLE human_record_ingestion
            NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
END;
$$;

-- Narrow SECURITY DEFINER helpers so the ingestion worker cannot update source_registry.state directly
-- (e.g., it can never activate a source, alter policy_version, or widen permissions).
CREATE OR REPLACE FUNCTION evidence.expire_source_permissions() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    affected integer;
BEGIN
    UPDATE evidence.source_registry
    SET state = 'paused', pause_reason = 'permission_expired'
    WHERE state = 'active' AND permission_expires_at <= clock_timestamp();
    GET DIAGNOSTICS affected = ROW_COUNT;
    RETURN affected;
END;
$$;

CREATE OR REPLACE FUNCTION evidence.pause_source_access_denied(p_source_id text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    UPDATE evidence.source_registry
    SET state = 'paused', pause_reason = 'source_access_denied'
    WHERE source_id = p_source_id AND state = 'active';
END;
$$;

REVOKE ALL ON FUNCTION evidence.expire_source_permissions() FROM PUBLIC;
REVOKE ALL ON FUNCTION evidence.pause_source_access_denied(text) FROM PUBLIC;
DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON FUNCTION evidence.expire_source_permissions() FROM %I', r);
            EXECUTE format('REVOKE ALL ON FUNCTION evidence.pause_source_access_denied(text) FROM %I', r);
        END IF;
    END LOOP;
END;
$$;

GRANT USAGE ON SCHEMA evidence TO human_record_ingestion;
GRANT EXECUTE ON FUNCTION evidence.expire_source_permissions() TO human_record_ingestion;
GRANT EXECUTE ON FUNCTION evidence.pause_source_access_denied(text) TO human_record_ingestion;

GRANT SELECT ON evidence.policy_versions, evidence.source_registry, evidence.documents,
    evidence.document_versions, evidence.document_version_content, evidence.ingestion_observations,
    evidence.jobs, evidence.source_ingestion_health, evidence.citation_monitors,
    evidence.connector_rate_limits, evidence.gdelt_query_cache, evidence.gdelt_discoveries,
    evidence.hdx_datasets
    TO human_record_ingestion;

GRANT INSERT ON evidence.documents, evidence.document_versions, evidence.document_version_content,
    evidence.ingestion_observations, evidence.jobs, evidence.fetch_attempts,
    evidence.source_ingestion_health, evidence.connector_rate_limits,
    evidence.gdelt_query_cache, evidence.gdelt_discoveries, evidence.hdx_datasets
    TO human_record_ingestion;

GRANT UPDATE (next_poll_at, last_sync_at, last_error, retry_count)
    ON evidence.source_registry TO human_record_ingestion;
GRANT UPDATE (latest_version_id, ingestion_revision, original_reference, citation_unavailable)
    ON evidence.documents TO human_record_ingestion;
GRANT UPDATE (state, lease_token, lease_until, attempt_count, last_error, next_attempt_at)
    ON evidence.jobs TO human_record_ingestion;
GRANT UPDATE (outcome, revision, observed_at)
    ON evidence.source_ingestion_health TO human_record_ingestion;
GRANT UPDATE (token, next_check_at, outcome, checked_at)
    ON evidence.citation_monitors TO human_record_ingestion;
GRANT UPDATE (next_allowed_at, consecutive_failures, circuit_open_until, last_status, last_error, updated_at)
    ON evidence.connector_rate_limits TO human_record_ingestion;
GRANT UPDATE (fetched_at, expires_at, response_json)
    ON evidence.gdelt_query_cache TO human_record_ingestion;
GRANT DELETE ON evidence.gdelt_query_cache TO human_record_ingestion;
GRANT UPDATE (
    title, organization_title, license_id, license_title, license_url, license_approved,
    metadata_modified, query_tag, caveats, resources, payload_sha256, source_id, synced_at
) ON evidence.hdx_datasets TO human_record_ingestion;
