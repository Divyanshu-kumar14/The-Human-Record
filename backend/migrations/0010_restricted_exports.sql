-- Only the database operator can approve a recipient and scope.
CREATE TABLE evidence.export_approvals (
    approval_id uuid PRIMARY KEY,
    actor_id uuid NOT NULL REFERENCES evidence.review_principals(actor_id),
    region text NOT NULL CHECK (length(region) BETWEEN 1 AND 80),
    starts_on date NOT NULL,
    ends_on date NOT NULL CHECK (ends_on - starts_on BETWEEN 0 AND 30),
    approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL CHECK (
        expires_at > approved_at AND expires_at - approved_at <= interval '24 hours'
    ),
    revoked_at timestamptz,
    rate_window timestamptz NOT NULL DEFAULT clock_timestamp(),
    rate_count integer NOT NULL DEFAULT 0 CHECK (rate_count BETWEEN 0 AND 5)
);
CREATE UNIQUE INDEX export_one_approval_per_actor ON evidence.export_approvals(actor_id)
WHERE revoked_at IS NULL;

-- Keep only the manifest needed to regenerate or revoke a copy, never the CSV.
CREATE TABLE evidence.restricted_exports (
    export_id uuid PRIMARY KEY,
    approval_id uuid NOT NULL REFERENCES evidence.export_approvals,
    methodology_version text NOT NULL,
    record_revisions jsonb NOT NULL CHECK (jsonb_typeof(record_revisions) = 'object'),
    generated_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at > generated_at),
    revoked_at timestamptz
);
