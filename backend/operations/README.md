# Restricted demo operations

## Environment and access

Use a dedicated PostgreSQL 17 cluster, approved synthetic fixture corpus, and separate demo/staging credentials. Keep the database and backend on private networks. During local testing bind the API to loopback. For shared access, provision a private HTTPS gateway that authenticates every participant before serving the client and all API routes, including native reader traffic. Deny direct access to the backend. Set `APP_ENV=demo` or `APP_ENV=staging` and the exact approved origin using the [Flutter build configuration](../../apps/tracker_flutter/README.md). Independently verify the gateway and identity provider before inviting participants.

1. Apply migrations using an owner connection and `python -m backend.migrate`. Create dedicated least-privilege database logins, using the [review grants](../review/README.md) and [publication grants](../publication/README.md). Keep the owner connection on the operator host. Do not share credentials across environments.
2. Configure a managed identity provider with MFA, live introspection and expiring role grants. Establish separate reviewer, publisher and administrator assignments. Verify disabled accounts lose access immediately.
3. Follow the [source policy](../../specs/Demo%20Corpus%20and%20Source%20Policy.md) and [ingestion and manual extraction instructions](../README.md). Use fictional English fixtures only. The demo caps are zero external fetches, external archives, paid services, and third-party model tokens. Disable RSS scheduling and the model worker. Obtain approval before changing any cap.
4. Start the API with `uv run --project backend --locked uvicorn backend.main:app --host 127.0.0.1` behind the authorized gateway. Serve the Flutter build from the approved origin. Grant reader access only to sanitized current views. Enforce TLS and no-store responses, and exclude request/response bodies, credentials and restricted data from gateway logs, traces and crash diagnostics.
5. Verify staff coverage, named private correction and safety contacts, access and retention register, encrypted backups, and the release gates in the [rehearsal record](../../specs/Restricted%20Demo%20Readiness.md).

## Staffed operations

For the controlled pilot, follow the [source health and evidence monitoring runbook](source-health.md) before enabling any external citation checks.

Run the following from a trusted operator host with its owner DSN in `DATABASE_URL`:

```sh
uv run --project backend --locked python -m backend.operations.metrics
```

Record the aggregate JSON daily and after incident response. It includes the median age of open jobs with known enqueue times (seconds), measured and total queue counts, failures grouped by queue kind/state, 24-hour completed fetch/parse success rate and p95 duration, reserved model spend in micro-USD, distinct claim revisions with terminal decisions in the same window, source coverage by type/state and pending publication events. The spend ratio is a conservative reservation measure, not a provider invoice or attribution of each attempt to a specific reviewed item. Compare median queue age with 86,400 seconds during staffed operation. Older jobs without an enqueue timestamp are counted but omitted from the median. Missing samples yield null. Monitor reader request p95 on the approved gateway using aggregate timings only. Alert the operator on failures, overdue queue work, unavailable dependencies, cap violations, and any pending withdrawal that cannot be reconciled.

Use `python -m backend.publication.reconcile` with the designated review service connection in `REVIEW_DATABASE_URL` until pending events reach zero. Current public projections are revoked transactionally; reconciliation retries bookkeeping after a failure. Verify affected IDs directly at the gateway.

## Daily encrypted backup

Run the PostgreSQL 17 client utilities and GnuPG on the backup host. Set libpq connection settings using a protected service/passfile or secret manager (including `PGSERVICE` or `PGHOST`, `PGPORT`, `PGUSER`, `PGDATABASE`). Install the designated recovery public key and independently verify its full fingerprint. The private decryption key belongs in the controlled recovery environment. A backup is a restricted artifact.

```sh
backend/operations/backup.sh /secure/backups/demo-20261228.gpg "$BACKUP_RECIPIENT_FINGERPRINT"
```

Configure a daily scheduler under the dedicated operator identity with the same protected environment, repository working directory and a private backup destination. Example scheduler command, to run at 02:00 UTC daily from the repository root:

```sh
backend/operations/backup.sh "/secure/backups/demo-$(date -u +%Y%m%d).gpg" "$BACKUP_RECIPIENT_FINGERPRINT"
```

The command fails on an existing filename or unsuccessful dump/encryption. It streams the custom archive directly to encryption and publishes the completed ciphertext atomically. Transfer encrypted archives to approved isolated storage, monitor completion and review retention daily. Apply the approved retention schedule (T01 proposes 14 days for demo backups); record deletion and verify the newest recoverable archive is less than 24 hours old. No external backup destination is assigned in this repository.

## Recovery and rollback

During a suspected compromise, failed migration or deployment rollback, pause publication and isolate the gateway. Record current withdrawals, source permissions, policy and access revocations in the restricted operator incident register independent of the backup. Preserve the failed instance for investigation. Never point live readers or workers at a recovery database during restoration.

On a **separate isolated recovery cluster**, configure libpq host and maintenance database, the recovery keyring, and a trusted archive from the authorized backup store. Use a new database name:

```sh
backend/operations/restore.sh /secure/backups/demo-20261228.gpg demo_recovery
```

The script creates a new database, revokes public connection privileges, restores without service ACLs, rotates review policy/grants, pauses sources and publishing, hides every recovered snapshot, clears methodology, invalidates pending/running ingestion and extraction work, and writes a quarantine audit event. On any error, keep the recovery cluster isolated and investigate; retry with a new database name. The backup is kept intact.

Before re-enabling service:

- Verify migration checksums and integrity, compare the restored records with the independent withdrawal/permission/access register, and record any lost work since backup.
- Confirm every restored public ID is withdrawn, methodology absent, publishing paused, sources inactive and privileged grants revoked. Reconcile publication events until clear and investigate residual events. Probe the reader using a dedicated test-only login after explicit gateway authorization.
- Reapply current source and review policies, roles and grants using verified identities. Reimport and screen permitted corrected evidence as required. Require fresh human review and explicit publication for any record authorized for restoration. Previously withdrawn or unconfirmed records stay withheld.
- Obtain operator and editorial/safety approval, then re-enable only the approved gateway and workers. Record measured recovery time against one working day. Restore or roll forward application artifacts against the validated schema; never deploy an earlier build to evade a safety gate.

## Incident checklist

| Incident | Immediate action | Evidence before closure |
| --- | --- | --- |
| Source permission revoked or unavailable | `python -m backend.ingest pause-source SOURCE_ID --reason permission_revoked`; disable polling | All dependent public records unavailable, current version links and queued reviews recorded |
| Material source correction | Pause affected release, import changed text under the same stable reference, review all dependent records and corrected candidates | Prior version retained internally with citation linkage, old IDs unavailable, corrected release has current approval and safe citation |
| Urgent takedown | Administrator withdraws the affected public IDs from reviewer workspace, including during global publishing pause | HTTP 410 or safe unavailable response, list exclusion, immutable audit and outbox reconciliation, foreground/reconnect checks |
| Systemic publication concern | Administrator pauses publishing from reviewer workspace | New or changed publication rejected, withdrawal still available |
| Untrusted correction report | Receive only through approved private channel; isolate and escalate any identifying or threatening material | Safe reference, restricted handling and owner decision; fresh review before any replacement |

For a correction, participants should supply the opaque public record ID, displayed source/version and concise issue through the approved private channel. Do not request identifying details or original documents in public channels. Urgent safety concerns go directly to the on-duty correction owner. Confirm the channel and owner before admitting participants. Follow the [staffed correction runbook](corrections.md) before enabling in-app intake.

## Rehearse locally

From the repository root, with Docker, the cached `postgres:17` image, GnuPG, Python and uv available:

```sh
backend/operations/rehearse.sh
```

Run `backend/operations/rehearse.sh --suite` for the full backend regression suite on a separate disposable cluster. Both commands run in the backend operations CI workflow.

The command creates a disposable loopback database and temporary synthetic encryption key, runs the real ingestion, extraction, review, reader, withdrawal, backup and recovery paths, prints aggregate timings, then removes the temporary database and key material. No remote source or model calls are required. The authentication provider response is stubbed while database role grants and review gates are exercised. The recovery probe restores a backup containing a then-visible record and confirms it is withheld, even though the later withdrawal was absent from the archive.
