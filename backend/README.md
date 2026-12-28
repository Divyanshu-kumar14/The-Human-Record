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

RSS captures store identifiers and hashes of the parsed item plus its channel language. They do not retain feed XML or unreviewed descriptions. Use queued `screen_version` IDs to compare the normalized text with the permitted source and then run `approve-text SOURCE_ID FILE VERSION_ID --language en --screened`. The file must normalize to the exact captured text. An optional `--citation` records an individually reviewed HTTPS reference, with registry permission, without fetching it. Items that fail screening remain withheld. Raw snapshots and restricted-class material are outside this intake path. No archive service is contacted.

`pause-source SOURCE_ID --reason permission_revoked` stops new work and records a policy change for re-review. Use `citation-unavailable SOURCE_ID REFERENCE` to record a known broken citation and `purge-expired SOURCE_ID` to delete expired text while retaining provenance metadata. Schedule retention cleanup through the trusted operator environment. Use `replay JOB_ID` for a dead poll after resolving the cause. Replays remain subject to current registry permissions and rate limits. Extraction and re-review jobs are durable handoffs for later workers.
