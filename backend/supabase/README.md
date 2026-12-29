# Supabase Backend & Authentication Setup

Project: **`the-human-record`** (`bfrstwebqlhwvonzdypl`) · Org: `Kanzo` · Region: `ap-south-1` (Mumbai) · Plan: **Free** · PostgreSQL `17.12` (leave `Kazoe` untouched).

## 1. Required Manual Dashboard Settings (not mutable via MCP)

Complete these in the Supabase Dashboard before creating accounts or starting the API:

1. **Disable public registration:** `Authentication -> Sign In / Providers -> User Signups` -> turn **Allow new users to sign up** **OFF**. (Verified `disable_signup: false` at provisioning.)
2. **Short-lived JWTs (mandatory):** `Authentication -> Sessions` -> set **JWT expiry limit** to **`900`** seconds (15 min) or lower. The backend strictly rejects tokens with `exp > now + 900`.
3. **Confirm TOTP MFA enabled:** `Authentication -> Multi-Factor Authentication` -> keep **App Authenticator (TOTP)** enabled.
4. **Disable / restrict Data API:** `Integrations -> Data API -> Settings` -> turn **Enable Data API** off (or disable auto-exposure). Neither `evidence` nor `reader` is granted to `anon`, `authenticated`, or `service_role`.
5. **Copy Supavisor Session Pooler host:** Open `https://supabase.com/dashboard/project/bfrstwebqlhwvonzdypl?showConnect=true&method=session` and copy the exact host (`aws-<index>-ap-south-1.pooler.supabase.com`, **port `5432`**). Never use transaction pooler port `6543` for migrations, `pg_dump`, or the backend (`SERIALIZABLE`, `SET LOCAL`, prepared statements).
6. **Set distinct random passwords for the 4 login roles** in SQL Editor (never commit or paste passwords into logs/chat):
   ```sql
   ALTER ROLE thr_review_login    WITH PASSWORD '<random-32+-chars>';
   ALTER ROLE thr_reader_login    WITH PASSWORD '<random-32+-chars>';
   ALTER ROLE thr_extractor_login WITH PASSWORD '<random-32+-chars>';
   ALTER ROLE thr_intake_login    WITH PASSWORD '<random-32+-chars>';
   ```
   Username format through Supavisor Session Pooler (`:5432`): `<role>.bfrstwebqlhwvonzdypl` (e.g. `thr_review_login.bfrstwebqlhwvonzdypl`). Always include `?sslmode=require`.

## 2. Database Architecture & Migrations

All 11 migrations (`0001_evidence.sql`–`0011_supabase_auth_sessions.sql`) are applied and recorded with SHA-256 checksums in `evidence.schema_migrations`. `backend/supabase/bootstrap.sql` locked down `evidence` and `reader` from `PUBLIC`, `anon`, `authenticated`, and `service_role`, created the 4 `NOLOGIN` group roles + 4 `LOGIN` roles, applied `backend/*/grants.sql`, and set `evidence.publication_control.paused = true`.

## 3. Environment Variables (server-side only, never in Flutter/git)

Generate `REVIEW_SESSION_KEY` with:
```sh
python3 -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
```

| Variable | Purpose |
| --- | --- |
| `REVIEW_AUTH_MODE` | `supabase` |
| `SUPABASE_URL` | `https://bfrstwebqlhwvonzdypl.supabase.co` |
| `SUPABASE_PUBLISHABLE_KEY` | Project publishable key (`sb_publishable_...`) — never a secret/service-role key |
| `REVIEW_JWT_ISSUER` | Optional; defaults to `<SUPABASE_URL>/auth/v1` |
| `REVIEW_JWT_AUDIENCE` | Optional; defaults to `authenticated` |
| `REVIEW_SESSION_KEY` | Base64url-encoded 32-byte key for AES-256-GCM encryption of DB-backed sessions |
| `REVIEW_WEB_ORIGIN` | Exact HTTPS origin serving app + API (no path/trailing slash) |
| `REVIEW_TRUST_PROXY_HEADERS` | Set to `1` only behind a reverse proxy that overwrites `X-Forwarded-For` |
| `DATABASE_URL` | Operator-only owner DSN (`postgres.bfrstwebqlhwvonzdypl` on `:5432`, `?sslmode=require`) |
| `REVIEW_DATABASE_URL` | `thr_review_login.bfrstwebqlhwvonzdypl` DSN on `:5432`, `?sslmode=require` |
| `READER_DATABASE_URL` | `thr_reader_login.bfrstwebqlhwvonzdypl` DSN on `:5432`, `?sslmode=require` |
| `EXTRACTION_DATABASE_URL` | `thr_extractor_login.bfrstwebqlhwvonzdypl` DSN (only when worker enabled) |
| `CORRECTION_DATABASE_URL` | `thr_intake_login.bfrstwebqlhwvonzdypl` DSN (only when intake staffed) |
| `TRACKER_ENV` | `demo`, `staging`, or `production` |
| `TRACKER_MIN_SAFE_BUILD` | Minimum safe Flutter build integer (default `2`) |
| `STATIC_WEB_DIR` | Optional path to built Flutter `build/web` directory for single-origin hosting |

## 4. Local Startup

```sh
uv sync --project backend --locked
# Verify migrations (reports 0 pending once DATABASE_URL is exported):
uv run --project backend --locked python -m backend.migrate
# Start API (disable access logs so auth requests/metadata stay out of logs):
uv run --project backend --locked uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-access-log
```
Note: `__Host-review_login` and `__Host-review_session` cookies are `Secure`, so full browser sign-in requires HTTPS (use an HTTPS dev proxy/tunnel or deployed staging HTTPS origin).

## 5. First Reviewer Account & TOTP MFA Enrollment

1. In Supabase Dashboard: `Authentication -> Users -> Add user -> Create new user` with the operator's email, strong password, and **Auto Confirm User** checked.
2. Copy the created user's **UUID** (`<user-uuid>`).
3. In SQL Editor (as owner `postgres`), bootstrap the first administrator principal with a bounded expiry (record in the operator access register):
   ```sql
   INSERT INTO evidence.review_principals (subject, roles, expires_at)
   VALUES ('<user-uuid>', ARRAY['administrator','reviewer'], now() + interval '30 days');
   ```
4. Open `https://<your-origin>/review-auth/start`, sign in with email + password.
   - Because this active principal has zero verified TOTP factors, the server redirects to `/review-auth/enroll` and displays a one-time QR code + manual setup key (`otpauth://totp/...`).
   - Scan with an authenticator app and submit the 6-digit TOTP code.
   - On success, the backend verifies `aal2` + `amr.method == "totp"` + `auth.sessions` + `auth.mfa_factors`, wipes the enrollment secret row, stores an AES-256-GCM encrypted session in `evidence.review_sessions`, sets `__Host-review_session`, and redirects to `/review`.
5. Subsequent sign-ins redirect through `/review-auth/mfa`. Provision additional reviewers via `POST /internal/v1/review-access` (never allow self-signup).

## 6. Free Hosting Deployment (Single Origin, No Custom Domain)

Because `__Host-` + `SameSite=Strict` cookies require the Flutter web app and FastAPI backend on the **same HTTPS origin**, serve both from one free HTTPS web service (e.g., Render Web Service Free or Koyeb Free — note free tiers sleep on idle and Supabase Free pauses after 7 days of inactivity):

1. Build Flutter web targeting your provider-generated HTTPS origin (replace `<origin>`):
   ```sh
   cd apps/tracker_flutter
   flutter pub get --enforce-lockfile
   flutter build web --release --no-pub --no-web-resources-cdn \
     --dart-define=APP_ENV=production \
     --dart-define=API_ORIGIN=https://<origin>
   ```
2. Copy `build/web/` into the backend image/artifact and set `STATIC_WEB_DIR=/app/web`, `REVIEW_WEB_ORIGIN=https://<origin>`, `TRACKER_ENV=production`, `REVIEW_AUTH_MODE=supabase`, and the server-side env vars above (no `DATABASE_URL` needed on the web service — only `REVIEW_DATABASE_URL` and `READER_DATABASE_URL`!).
3. Start command: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT --no-access-log --workers 2` (safe across multiple workers because sessions, login/MFA state, revocations, and rate limits live in PostgreSQL).
4. **Do NOT commit secrets** or put `DATABASE_URL` / `service_role` keys in the web service or Flutter build.

## 7. Encrypted Backups & Tested Restoration (Free Plan Compensating Control)

Supabase Free has **no automated backups or PITR**. Use `backend/operations/backup-supabase.sh` (dumps only `evidence` + `reader`):

```sh
export PGHOST="<pooler-host>" PGPORT=5432 PGUSER="postgres.bfrstwebqlhwvonzdypl" PGDATABASE=postgres PGSSLMODE=require
# Prompt password via ~/.pgpass (chmod 600) or libpq secret manager, never CLI args.
backend/operations/backup-supabase.sh /secure/backups/thr-$(date -u +%Y%m%d).gpg "$BACKUP_RECIPIENT_FINGERPRINT"
```

Restore onto a **separate isolated PostgreSQL 17 recovery database** using `backend/operations/restore.sh` (which quarantines restored records, pauses publication, revokes roles, and clears methodology):
```sh
backend/operations/restore.sh /secure/backups/thr-20261229.gpg thr_recovery_20261229
```
Supabase Auth users/MFA factors are **not** included in schema-scoped backups; after recovery, re-create or verify Auth identities independently and compare `evidence.review_principals` against the operator access register before re-enabling access.

## 8. First Real Report & Publication Gate

Public publication stays **paused** (`evidence.publication_control.paused = true`) until the gates in `docs/PUBLIC-READINESS.md` are signed off:

1. Approve an editorial & source policy row in `evidence.policy_versions` (`rules.publication.enabled = false` until ready) and activate it via `POST /internal/v1/review-policy`.
2. Register the individually approved real source in `evidence.source_registry` (`connector_type = 'manual'`, `retention_class = 'internal'`, `public_citation_allowed = true`, explicit `permission_reference`, `owner`, `approved_by`, `reviewed_at`).
3. Import the screened UTF-8 report via `uv run --project backend --locked python -m backend.ingest import-text <source_id> ./report.txt <ref> --language en --screened`.
4. Draft claims manually (`backend.extract manual-draft <job_id> selection.json`), attach incident/lineage/assessment reviews, and complete primary + distinct secondary reviewer approvals in `/review`.
5. Only after all readiness gates pass: add reviewed citation metadata + `approved_text` in a new approved policy version, activate it, unpause `POST /internal/v1/publication-control`, and publish via `POST /internal/v1/publications`.

## 9. Phase 2: Real Data Ingestion & Automated Evidence Processing

Additional server-side environment variables:

| Variable | Purpose |
| --- | --- |
| `RELIEFWEB_APPNAME` | Pre-approved ReliefWeb API v2 `appname` (request at https://apidoc.reliefweb.int/#appname; unapproved names return HTTP 403 since Nov 1, 2025) |
| `GEMINI_API_KEY` | Gemini Developer API key (sent only via `x-goog-api-key` header; never exposed to Flutter or URLs) |
| `GEMINI_MODEL` | Optional; defaults to `gemini-2.5-flash` |

> **Privacy warning (Gemini Free Tier):** Free-tier Gemini prompts may be used by Google to improve models. Only set `external_processing_allowed = true` on publicly permitted, non-restricted, already-screened sources (`evidence.model_extraction_input` enforces this gate). Keep restricted or sensitive documents manual-only.

Operator commands (run from repo root with `DATABASE_URL` or `EXTRACTION_DATABASE_URL` exported):

```sh
# Register an approved ReliefWeb API v2 source (licensing defaults remain fail-closed unless flags passed):
uv run --project backend --locked python -m backend.ingest source-register reliefweb-reports \
  --organization "ReliefWeb (OCHA)" --connector api --policy-version "<approved-policy>" \
  --owner "<owner>" --host api.reliefweb.int --content-type application/json \
  --api-endpoint https://api.reliefweb.int/v2/reports --poll-interval 3600 \
  --permission-ref "<legal-ref>" --approved-by "<reviewer>" --public-citation-allowed --activate

# List sources / inspect dead-letter queue / run bounded scheduler loop:
uv run --project backend --locked python -m backend.ingest source-list
uv run --project backend --locked python -m backend.ingest list-dead
uv run --project backend --locked python -m backend.ingest run-loop --interval 60

# Secure SSRF-pinned manual URL intake (queues screen_version; never auto-publishes):
uv run --project backend --locked python -m backend.ingest import-url <source_id> https://<approved-host>/report.pdf \
  --content-type application/pdf --language en

# Manual screened PDF intake (uses Poppler pdftotext with 5 MB / 50-page / 15s bounds):
uv run --project backend --locked python -m backend.ingest import-pdf <source_id> ./report.pdf REF-001 --language en --screened

# Gemini extraction worker (requires EXTRACTION_DATABASE_URL + GEMINI_API_KEY; non-English versions hold as translation_required):
uv run --project backend --locked python -m backend.extract work-once-gemini \
  --extractor-version gemini-2.5-flash-1 --max-attempt-microusd 5000 --daily-microusd 500000 --rpm-limit 10
```

Duplicate incident/claim candidates are surfaced read-only at `GET /internal/v1/reviews/{claim_id}/duplicates` (`auto_merge: false`). Operational metrics (`python -m backend.operations.metrics`) include `ai_tokens_24h`, `dead_letter_jobs`, `language_coverage`, and `publication_paused`.

