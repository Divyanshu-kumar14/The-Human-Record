-- Run only on the isolated restored database, before any service grants.
UPDATE evidence.publication_control SET paused = true, generation = gen_random_uuid();
-- Policy rotation also revokes every public record, deletes methodology and emits withdrawal events.
UPDATE evidence.review_policy SET generation = gen_random_uuid();
-- Explicitly fence all restored snapshots even if the saved policy table was empty.
WITH revoked AS (
    UPDATE reader.records SET withdrawn = true WHERE NOT withdrawn
    RETURNING public_id, revision
)
INSERT INTO evidence.publication_outbox(public_id, revision, action)
SELECT public_id, revision, 'withdraw' FROM revoked;
UPDATE reader.records SET review_after = clock_timestamp();
DELETE FROM reader.methodology;
UPDATE evidence.review_principals SET roles = '{}', expires_at = clock_timestamp();
DO $$
BEGIN
    IF to_regclass('evidence.corrections') IS NOT NULL THEN
        UPDATE evidence.corrections SET description = NULL;
    END IF;
    IF to_regclass('evidence.export_approvals') IS NOT NULL THEN
        UPDATE evidence.export_approvals SET revoked_at = clock_timestamp() WHERE revoked_at IS NULL;
        UPDATE evidence.restricted_exports SET revoked_at = clock_timestamp() WHERE revoked_at IS NULL;
    END IF;
    IF to_regclass('evidence.translation_pairs') IS NOT NULL THEN
        UPDATE evidence.translation_qualifications SET revoked_at=clock_timestamp() WHERE revoked_at IS NULL;
        DELETE FROM evidence.translation_transliterations;
        DELETE FROM evidence.document_version_content p USING evidence.document_versions v
        WHERE p.version_id=v.version_id AND v.parser_version='translation-review-1';
    END IF;
END;
$$;
UPDATE evidence.source_registry SET state = 'paused', pause_reason = 'restore_quarantine'
WHERE state = 'active';
UPDATE evidence.jobs SET state = 'dead', lease_token = NULL, lease_until = NULL,
    last_error = 'restore_quarantine'
WHERE state IN ('pending', 'running') AND kind IN ('poll_source', 'screen_version', 'extract_version');
INSERT INTO evidence.review_audit(action, reason) VALUES ('restore_quarantine', 'restore_quarantine');
