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
