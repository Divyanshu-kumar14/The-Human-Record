# Source health and evidence changes

## Approve coverage before scheduling

The restricted demo remains synthetic with zero external fetches. For a controlled pilot, assess each proposed source individually against the [source policy](../../specs/Demo%20Corpus%20and%20Source%20Policy.md). Record the responsible owner, reviewer and review date, permission reference and expiry, approved hosts and media types, polling and byte caps, citation rights, and retention class and duration. Create an approved `evidence.policy_versions` record before applying policy changes to `evidence.source_registry`. Each registry generation preserves its settings in `evidence.source_policy_history`. Existing sources with unspecified expiry need an explicit time-bound approval before citation monitoring can be enabled.

Only explicitly reviewed, retained English plain-text reports with a canonical approved HTTPS citation and exact captured bytes qualify for automatic citation checks. Import the report using `import-text` with `--citation`, then attest that the original link and contents are safe to monitor.

```sh
uv run --project backend --locked python -m backend.ingest monitor-citation SOURCE REFERENCE --reviewed
```

Use the existing RSS scheduler for approved feeds. Treat HTML, PDF, alternate citation links and opaque references as manual checks. A rolling feed omitting a report does not establish removal. Never treat source coverage counts as a measure of all civilian harm.

## Staff the monitoring queue

After pilot approval, schedule the following periodically on the trusted operator host with its protected `DATABASE_URL`. Each invocation expires overdue permissions and checks at most one due citation. Size the schedule to the individually approved caps and the number of watches. Citation and feed checks share the source polling limit. For a source using both, schedule the citation check before scheduling RSS work. Keep the existing retention purge and publication reconciliation schedules active.

```sh
uv run --project backend --locked python -m backend.ingest monitor-once
uv run --project backend --locked python -m backend.operations.source_health
uv run --project backend --locked python -m backend.operations.source_health --followups
```

Apply the updated review grants after migration. Reviewers and administrators can open **Source health** in the desktop review queue. The operator view shows source ownership, version and permission status, retention, feed health, citation coverage gaps and pending follow-ups. Inspect a follow-up for its exact claim revisions and evidence versions. Use `--citations --source SOURCE` for per-document check status and `--job JOB_ID` for historical affected links. All lists use bounded pages and expose a continuation cursor.

Changed report bytes create an unscreened version and invalidate prior publication eligibility. Missing citations are withheld. Access denial pauses the source, as do expiry and explicit permission revocation. A transient fetch failure remains visible for investigation. Confirm the source owner has investigated the change, route the affected revisions for prioritized review, and reconcile pending withdrawals. Review the new version under its currently authorized policy before approving or publishing again. If a previously missing citation becomes accessible, inspect and explicitly re-register it before re-review. Use `pause-source SOURCE --reason permission_revoked` for a known revocation and `citation-unavailable SOURCE REFERENCE` for a manual broken-link finding.

After investigating and routing a follow-up, acknowledge it with `python -m backend.ingest complete-followup JOB_ID --reviewed` using the same `uv` prefix. Acknowledgment records operator audit history. Review and publication eligibility still depend on current screened evidence and approval. The migration records surviving affected links for existing follow-up jobs and captures exact links for new jobs.

## Rehearsal and release gates

The regression suite exercises a changed report, unchanged repeated checks, a deleted citation, recovery requiring explicit re-review, denied source access, permission revocation and expiry during an in-flight request. It checks publication withdrawal, immutable affected revisions, owner routing, and role-restricted operator access. Run `backend/operations/rehearse.sh --suite` and the quarantined restore rehearsal before enabling a pilot. Real-source rights, staffing, monitoring cadence and coverage assessments require individual operator sign-off before external fetching or expanded distribution.
