# Backend foundation

Run these commands from the repository root with Python 3.12+, uv, and a PostgreSQL 17 database. Supply `DATABASE_URL` through the environment using an account with permission to create the `evidence` schema and its objects.

```sh
uv sync --project backend --locked
uv run --project backend --locked python -m backend.migrate
uv run --project backend --locked uvicorn backend.main:app
```

`GET /healthz` is the process liveness check. Evidence is stored in the private `evidence` schema. The application exposes no evidence endpoints in T02.

Migration files are applied in filename order under a transaction lock. If a migration fails, PostgreSQL rolls back the pending batch. Once a migration is applied, add the next numbered file for schema changes. Restore from a verified backup if a later production rollback cannot be handled with a forward migration.

Offsets are zero-based Unicode code points with an exclusive end. Hashes identify exact bytes. The normalized hash covers UTF-8 text and the version records its parser and normalization versions. Evidence spans reference the version instead of storing a duplicate excerpt. Authorized privacy deletion can remove the retained text and locator in `document_version_content` while preserving the provenance anchor. Remove any external object separately. Deleting linked metadata requires explicit resolution of its dependencies.

Null bounds are meaningful. Approximate counts have their own reported value. One-sided bounds carry a comparator, and explicit none reported, unquantified and not reported have distinct states. These constraints preserve the reported shape. Source interpretation, scope comparison and publication eligibility are reviewed in later tasks.

To run the constraint suite, set `TEST_DATABASE_URL` to a disposable PostgreSQL database. The suite applies the migrations, inserts synthetic rows and rolls the fixture writes back.

```sh
uv run --project backend --locked python -m unittest discover -s backend/tests -v
```

The extraction integration tests also use curl 8.4 or newer and create and drop isolated databases and a temporary role. Use a disposable PostgreSQL instance with a test account that can create databases and roles.

## Ingesting approved sources

Use the ingestion CLI from a trusted operator environment with `DATABASE_URL` set. A clean database starts without any source entries. Follow the [demo source policy](../specs/Demo%20Corpus%20and%20Source%20Policy.md) before enabling one. For a local synthetic demo, register only this fixture source after migrating.

```sql
INSERT INTO evidence.policy_versions (version, rules, effective_on, reason)
VALUES ('demo-fixture-v1', '{"scope":"synthetic only"}', CURRENT_DATE, 'Local demo fixtures');

INSERT INTO evidence.source_registry (
    source_id, organization, connector_type, policy_version, state, owner,
    allowed_content_types, max_bytes, retention_class, retention_days
) VALUES (
    'synthetic-seed', 'Synthetic fixtures', 'fixture', 'demo-fixture-v1', 'active', 'Local operator',
    ARRAY['text/plain'], 8192, 'internal', 30
);
```

Save an exact synthetic example as UTF-8 plain text. Import it with a stable opaque reference and confirm that the contents are safe and permitted for internal retention.

```sh
uv run --project backend --locked python -m backend.ingest import-text \
  synthetic-seed ./synthetic-example.txt SYN-D1 --language en --screened
```

After a real RSS source is individually approved, record its configured HTTPS feed URL, exact approved hosts, RSS media types, polling interval and byte limit in the registry. The RSS worker needs curl 8.4 or newer. Run `python -m backend.ingest schedule` periodically and `python -m backend.ingest work-once` to process a due poll, using the same `uv run --project backend --locked` prefix. Only the configured feed and approved redirects are fetched. Each poll considers up to the first 100 RSS 2.0 items. Feed items without a stable GUID or HTTPS link are skipped. The feed channel must declare English for its items to be eligible for screening. Absence from a rolling feed does not establish withdrawal.

## Claim extraction

For the demo, use manual drafting and leave the model worker disabled. The current [held-out evaluation](evaluation/README.md#recorded-baseline) measured 73.8% recall against an 80% target.

The ingestion workflow queues an `extract_version` job once it retains screened text. Extraction records an internal candidate revision or a hold reason and links each candidate to exact offsets on the screened version. Subgroups link to their parent count. Each count keeps its reported meaning, and reporting cutoffs stay with their respective aggregate claims. The supported sentence patterns cover screened English fixtures and explicitly worded counts. Other phrasing, ambiguous context, privacy markers and incomplete spans go on hold. Editorial review is required for every candidate.

### Model worker

After migrating, create a PostgreSQL group role named `human_record_extractor` and apply `backend/extraction/grants.sql` as the schema owner. Use a dedicated login that inherits only that group’s grants in `EXTRACTION_DATABASE_URL`. The grants expose the extraction queue, the screened and externally permitted input function, and the candidate storage. Configure a broker approved under the source policy and protect its Unix socket with filesystem permissions. The broker holds the upstream provider configuration and credentials.

```sh
uv run --project backend --locked python -m backend.extract work-once \
  --socket /run/human-record/extraction.sock --extractor-version example-1 \
  --max-attempt-microusd 5000 --daily-microusd 500000
```

Run the worker periodically. The broker contract is `POST /extract` over the supplied socket. The JSON request includes untrusted normalized text, version references, the span schema and token limits. Enforce these limits with the provider’s tokenizer and request controls, disable tools, and return the raw schema-conforming JSON object. Use HTTP 429 for quota exhaustion and 5xx for transient failures. The worker limits calls to 15 seconds and provider attempts to three per job. It opens the circuit for two minutes after three consecutive failed attempts. Change `--extractor-version` when changing model or broker behavior.

Set both spend limits from the approved provider pricing and use the same limits across worker invocations. The worker reserves each attempt’s configured upper cost before sending it and totals reservations by UTC day. The broker must keep the complete cost of each request, including any internal retries, within that upper cost. The examples use millionths of a US dollar. Cache hits reuse offsets, and each hit is validated against the currently permitted text.

### Manual drafts and reprocessing

Use `DATABASE_URL` from a trusted operator environment. Select whole sentences, copying the exact screened text and counting Unicode code points from zero. The `end` offset is exclusive. A single sentence occupying the complete normalized fixture can use this selection file:

```json
{"spans":[{"start":0,"end":26,"quote":"10 civilians were injured."}]}
```

```sh
uv run --project backend --locked python -m backend.extract manual-draft JOB_ID selection.json
uv run --project backend --locked python -m backend.extract reprocess JOB_ID REQUEST_UUID
```

Manual drafting works with screened text when the broker is unavailable or external processing is disallowed. For unreadable or unsupported source text, an operator can import a corrected screened version with provenance before selecting spans. Reprocessing a completed or dead job queues a new draft with the same evidence version while it remains permitted. Reuse the request UUID when retrying the same reprocessing request. Earlier candidate revisions and holds remain available for review.

RSS captures store identifiers and hashes of the parsed item plus its channel language. They do not retain feed XML or unreviewed descriptions. Use queued `screen_version` IDs to compare the normalized text with the permitted source and then run `approve-text SOURCE_ID FILE VERSION_ID --language en --screened`. The file must normalize to the exact captured text. An optional `--citation` records an individually reviewed HTTPS reference, with registry permission, without fetching it. Items that fail screening remain withheld. Raw snapshots and restricted-class material are outside this intake path. No archive service is contacted.

`pause-source SOURCE_ID --reason permission_revoked` stops new work and records a policy change for re-review. Use `citation-unavailable SOURCE_ID REFERENCE` to record a known broken citation and `purge-expired SOURCE_ID` to delete expired text while retaining provenance metadata. Schedule retention cleanup through the trusted operator environment. Use `replay JOB_ID` for a dead poll after resolving the cause. Replays remain subject to current registry permissions and rate limits. Extraction and re-review jobs are durable handoffs for later workers.

## Incident and lineage review

Use the [internal review operations](matching/README.md) to suggest incident matches, review evidence origins, attach or retract exact accounts, and record separate harm and attribution assessments.

## Reviewer API

See [review/README.md](review/README.md) for the managed authentication configuration, reviewer database grants, policy initialization, revision and approval contracts, and receipt recovery.

## Restricted demo operations

Use the [operator runbook](operations/README.md) for synthetic rehearsal, internal metrics, daily encrypted backup and quarantined recovery. Shared demo admission is governed by the [readiness record](../specs/Restricted%20Demo%20Readiness.md).
