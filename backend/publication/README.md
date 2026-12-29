# T11 public projection and withdrawal

Apply migrations with the schema owner, reapply `backend/review/grants.sql`, create a NOLOGIN group `human_record_reader`, and apply [grants.sql](grants.sql). Use a separate login inheriting only that group for `READER_DATABASE_URL`. The reader endpoints use read-only transactions and the current projection view, with no evidence-vault grants. The existing reviewer service continues to use `REVIEW_DATABASE_URL`. Serve `/v1/*` over HTTPS and bypass intermediary caches for these routes.

## Editorial configuration

An approved, immutable `evidence.policy_versions.rules` object must contain explicit publication metadata. Select that policy through `POST /internal/v1/review-policy` as an administrator. Use a public methodology version (1–40 letters, digits, dots, underscores or hyphens). For example, with fictional values and a real internal document-version UUID supplied by the operator:

```json
{
  "publication": {
    "enabled": true,
    "approved_text": ["Fictional broad region", "Reported estimate"],
    "citations": {
      "<exact document-version UUID>": {
        "label": "Reviewed fictional report",
        "publisher": "Fictional publisher",
        "version_ref": "Reviewed reference A",
        "public_url": "https://example.org/reviewed-report",
        "published_on": null
      }
    }
  }
}
```

Review all labels, public references, qualifiers, geography, date notes and attribution labels for safety and citation reachability before approving the policy. Attribution entries in `approved_text` use the exact combined actor and proposition label shown in the preview. A new policy (with renewed review) is required to change this metadata. A missing or unsafe citation, unapproved free text, unsupported scope, count outside the contract's exact integer range, or incompatible geography prevents release. The optional `public_url` must be explicitly reviewed for the exact source version. It permits only public HTTPS hostnames and simple paths, with no query, fragment, port or credentials. Omit the field when a safe link is unavailable. The projection excludes raw source URLs, excerpts, storage references and internal identifiers. Source permission, screening, retention, content availability, current policy and exact version must still pass the existing evidence gate.

The publisher reviews the complete projection and hash, then submits `POST /internal/v1/publications` with the claim revision and hashes, publication hash, expected public revision (null for first release), reason and an idempotency key. All incident members must have current independent approvals where required. The publisher role can fetch the sanitized preview at `GET /internal/v1/publications/preview/{claim_id}`; a desktop reviewer with both reviewer and publisher grants can publish from the workspace. The administrator can pause or resume new releases using `GET/POST /internal/v1/publication-control` and its current generation. Publisher or administrator can withdraw an existing record with `POST /internal/v1/publications/{public_id}/withdraw`, expected revision, reason and idempotency key. Withdrawal remains available during a publication pause.

## Freshness and reconciliation

Every public read checks the authoritative revision and expiry through `reader.current_records`. Responses, including errors, use `Cache-Control: no-store`. There are no external search indexes, exports or record caches in T11. A dependency mutation revokes affected records in the same database transaction, and a policy change revokes all prior-policy records. A shared transaction fence prevents concurrent source/review changes from slipping past the release gate. Approval or retention expiry also hides a record without waiting for a worker. Withdrawn IDs return a neutral 410 response, with no historical payload; reapproved replacements use the existing ID and a new immutable revision.

The publication and withdrawal transactions append durable outbox events. Run `python -m backend.publication.reconcile` with the reviewer service DSN to reconcile up to 100 pending events against the current database projection. A failed transaction leaves events pending for retry. This command acknowledges the authoritative database projection only. Any later external cache or search service must gain its own confirmed invalidation delivery before it is enabled. See the [restricted CSV export approval and operations guide](exports.md) for T23.

Run the backend tests against a disposable PostgreSQL 17 database. Real-source editorial approval, deployed identity-provider verification and externally cached delivery are separate rollout work.
