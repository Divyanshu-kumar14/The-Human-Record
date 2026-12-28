# Reviewer workspace

Open `/#/review` from the HTTPS desktop web reader. The browser signs in through the backend's managed OAuth provider. See the [backend reviewer setup](../../../../../backend/review/README.md) for deployment and session configuration. Native desktop operators use the desktop browser for T10. Native secure session storage is planned for T16.

The queue, claim/public preview and evidence/lineage panes use labeled tabs in narrower windows. Reviewers can amend drafts, inspect exact evidence versions, review matching and lineage, assess incidents, review attribution and record decisions. Every write is confirmed and uses the current input revision, a reason and an idempotency key. Stale inputs require comparison before reapplying edits. An interrupted write can be checked by its receipt key. Session loss hides the workspace; a new authenticated identity clears its previous state.

T11 enables publication for reviewers with the publisher role and withdrawal for reviewers with publisher or administrator grants. Review the complete public projection before confirming release. Publication blockers are displayed alongside the preview. The workspace requires an online session; drafts and pending receipts are in memory and are cleared when the workspace is closed or the session is revoked.
