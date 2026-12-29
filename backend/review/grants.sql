GRANT USAGE ON SCHEMA evidence TO human_record_review;
GRANT SELECT ON evidence.latest_claim_revisions, evidence.review_evidence,
    evidence.claim_revisions, evidence.claim_evidence, evidence.evidence_spans,
    evidence.policy_versions, evidence.review_policy, evidence.review_principals,
    evidence.review_flags, evidence.review_decisions, evidence.review_receipts,
    evidence.coarse_places, evidence.coarse_place_aliases, evidence.incidents,
    evidence.incident_claims, evidence.match_decisions, evidence.lineage_reviews,
    evidence.document_versions, evidence.incident_assessments, evidence.attribution_reviews,
    evidence.attribution_evidence, evidence.current_incident_assessments,
    evidence.current_attribution_reviews, evidence.extraction_candidates, evidence.extraction_runs
    TO human_record_review;
GRANT SELECT (version_id, normalized_text) ON evidence.document_version_content TO human_record_review;
GRANT INSERT ON evidence.claim_revisions, evidence.claim_evidence, evidence.incidents,
    evidence.match_decisions, evidence.incident_claims, evidence.lineage_reviews,
    evidence.incident_assessments, evidence.attribution_reviews, evidence.attribution_evidence,
    evidence.review_principals, evidence.review_policy, evidence.review_flags,
    evidence.review_decisions, evidence.review_receipts, evidence.review_audit TO human_record_review;
GRANT UPDATE (roles, expires_at) ON evidence.review_principals TO human_record_review;
GRANT UPDATE (version) ON evidence.review_policy TO human_record_review;
GRANT UPDATE (resolved_at) ON evidence.review_flags TO human_record_review;
GRANT UPDATE (revision, merged_into) ON evidence.incidents TO human_record_review;
GRANT UPDATE (closed_by) ON evidence.incident_claims TO human_record_review;
-- PostgreSQL row locks require UPDATE permission on at least one column.  The immutable
-- revision trigger prevents the service from updating this column.
GRANT UPDATE (revision) ON evidence.claim_revisions TO human_record_review;
GRANT USAGE ON SCHEMA reader TO human_record_review;
GRANT SELECT, INSERT ON reader.records, reader.snapshots TO human_record_review;
GRANT UPDATE (revision,withdrawn,valid_until,review_after,correction_review_required) ON reader.records TO human_record_review;
GRANT SELECT, INSERT, UPDATE ON reader.methodology TO human_record_review;
GRANT SELECT, INSERT ON evidence.publication_subjects, evidence.publication_dependencies,
    evidence.publication_outbox TO human_record_review;
GRANT DELETE ON evidence.publication_dependencies TO human_record_review;
GRANT SELECT ON evidence.publication_control TO human_record_review;
GRANT UPDATE (paused,generation) ON evidence.publication_control TO human_record_review;
GRANT UPDATE (reconciled_at) ON evidence.publication_outbox TO human_record_review;
GRANT SELECT ON evidence.operator_source_health, evidence.operator_source_followups,
    evidence.operator_citation_health, evidence.source_followup_claims TO human_record_review;
GRANT SELECT ON evidence.corrections TO human_record_review;
GRANT UPDATE (description,acknowledged_at,withheld_revision,closed_at,disposition)
    ON evidence.corrections TO human_record_review;
GRANT SELECT ON reader.current_records TO human_record_review;
GRANT SELECT ON evidence.export_approvals TO human_record_review;
GRANT UPDATE (rate_window, rate_count) ON evidence.export_approvals TO human_record_review;
GRANT SELECT, INSERT ON evidence.restricted_exports TO human_record_review;
GRANT UPDATE (revoked_at) ON evidence.restricted_exports TO human_record_review;
GRANT SELECT, INSERT, DELETE ON evidence.review_sessions TO human_record_review;
GRANT UPDATE (revoked_at) ON evidence.review_sessions TO human_record_review;
GRANT SELECT, INSERT, DELETE ON evidence.review_login_state TO human_record_review;
GRANT UPDATE (csrf_hash, attempts, consumed_at) ON evidence.review_login_state TO human_record_review;
GRANT SELECT, INSERT ON evidence.review_revoked_sessions TO human_record_review;
GRANT SELECT, INSERT, DELETE, UPDATE (window_start, attempts) ON evidence.review_auth_rate_limits TO human_record_review;
DO $$
BEGIN
    IF to_regprocedure('evidence.supabase_session_active(uuid,uuid)') IS NOT NULL THEN
        GRANT EXECUTE ON FUNCTION evidence.supabase_session_active(uuid, uuid) TO human_record_review;
    END IF;
END;
$$;
GRANT SELECT ON evidence.current_translation_pairs, evidence.translation_qualifications,
    evidence.translation_reviews TO human_record_review;
GRANT INSERT ON evidence.translation_reviews TO human_record_review;
