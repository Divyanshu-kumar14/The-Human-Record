GRANT USAGE ON SCHEMA evidence TO human_record_extractor;
GRANT EXECUTE ON FUNCTION evidence.model_extraction_input(bigint) TO human_record_extractor;

GRANT SELECT ON evidence.extraction_jobs, evidence.extraction_attempts, evidence.extraction_cache,
    evidence.extraction_candidates, evidence.evidence_spans TO human_record_extractor;
GRANT UPDATE (state, attempt_count, next_attempt_at, lease_token, lease_until, last_error)
    ON evidence.extraction_jobs TO human_record_extractor;
GRANT UPDATE (outcome, provider, model, input_tokens, output_tokens, cached_tokens, actual_microusd, http_status)
    ON evidence.extraction_attempts TO human_record_extractor;
GRANT SELECT (version_id, normalized_length, language) ON evidence.document_versions TO human_record_extractor;
GRANT SELECT (claim_id, revision) ON evidence.claim_revisions TO human_record_extractor;

GRANT INSERT ON evidence.extraction_attempts, evidence.extraction_cache, evidence.extraction_runs,
    evidence.extraction_candidates, evidence.evidence_spans, evidence.claim_revisions, evidence.claim_evidence
    TO human_record_extractor;
