# Restricted CSV exports

Keep live exports disabled until the independent disclosure, privacy and abuse review signs off on the exact release scope. A working synthetic rehearsal is one input to that decision. Migrations start with an empty approval register.

## Review and enablement

1. Record the accountable approvers, named publisher, authorized purpose and recipients, exact broad region and date window, CSV columns, delivery channel, and approval expiry in the private release register. Review the combined disclosure risk across existing publications, related exports and outside datasets. Confirm redistribution rights, retention, withdrawal contacts and the procedure for previously downloaded copies.
2. Apply migrations and the updated [review grants](../review/grants.sql). Restrict the export routes to the approved HTTPS reviewer gateway. Require the existing reviewer authentication, a current publisher role and a separate approval for the authenticated actor. Keep response bodies, session credentials and export parameters out of intermediary logs and caches.
3. As the database operator, insert the approved values into `evidence.export_approvals` using `approval_id`, `actor_id`, `region`, `starts_on`, `ends_on` and `expires_at`. Use the reviewed approval UUID and the publisher's internal actor UUID. The date window is inclusive and covers at most 31 days. Expiry is at most 24 hours after approval. Set the previous approval's `revoked_at` before granting a replacement, even if the previous approval has expired.

## Create, download and revoke

| Request | Result |
| --- | --- |
| `POST /internal/v1/exports?region=…&from=YYYY-MM-DD&to=YYYY-MM-DD` | Creates a manifest for the exact approved scope. The 201 response returns `export_id`, `expires_at`, `methodology_version` and `rows`. Records must have a projected period with both dates inside the window. An empty result returns 404. More than 20 rows returns 409. |
| `GET /internal/v1/exports/{export_id}` | Downloads the CSV for the requesting publisher while the export, approval, methodology and every pinned record revision are current. A stale, withdrawn or expired export returns 410. |
| `DELETE /internal/v1/exports/{export_id}` | Revokes the publisher's own export and returns 204. Remains available if publication is paused or the approval or export has expired, while the publisher role is current. |

Creation and download share a limit of five requests per approval per 60 seconds and return 429 when throttled. Both require publication to be unpaused. The manifest pins exact revisions for up to 15 minutes or until the approval or publisher grant expires, whichever is earlier. The server builds each download on demand and retains no CSV payload.

CSV schema version 1 has the columns `export_schema_version`, `methodology_version`, `public_id`, `revision`, `region`, `event_start`, `event_end`, `event_precision`, `harm_types`, `support_labels` and `contention_labels`. Label lists use `|` as a separator. The fixed schema omits approval IDs, titles, narratives, counts, citations and raw evidence.

## Incident response and verification

Set the approval's `revoked_at` as the database operator to stop downloads for all its exports. For a record-specific withdrawal, follow the [publication procedure](README.md) and verify that the reader record and its previously issued export reference are unavailable. Close the export routes at the gateway when the whole capability needs to stop. For distributed copies, use the disclosed recipient contact and withdrawal procedure. A recipient's downloaded CSV may survive server revocation.

Record approval and operator revocation in the private release register. The reviewer audit records creation, download and export revocation against the export reference. Retain metadata and audit events according to the approved retention schedule, including encrypted backups. Quarantine restore revokes existing approvals. Reconcile withdrawals before reopening the reviewer gateway and obtain fresh approval before resuming exports.

Rehearse with fictional data. Verify the disabled state, denied cross-actor access, role and approval expiry, shared rate limit, row-cap failure, exact column set, and spreadsheet safety for formula-like cells. Verify that changing a pinned revision, withdrawing a record or revoking the approval makes the prior CSV unavailable. Record gateway denials, audit references and restore results before requesting live release.
