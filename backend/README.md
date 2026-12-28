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
