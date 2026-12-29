# Restricted HTTPS web staging

Use `staging.conf` on a dedicated nginx gateway for the authorized staging
network and corpus. The checked-in host and the CI artifact use a reserved
`.invalid` origin. For a shared rehearsal, provision the approved staging DNS,
certificate, identity provider and separate dataset first. Record participant
approval and the intended support scope in the
[public readiness record](../../docs/PUBLIC-READINESS.md).

## Build and stage

1. Start a single API process on `127.0.0.1:8000` on the gateway host, using
   `TRACKER_ENV=staging`, the approved `TRACKER_MIN_SAFE_BUILD`, and the isolated
   staging database and role grants. Disable API access logs. Configure the
   staging identity provider and set `REVIEW_WEB_ORIGIN` to the exact approved
   HTTPS origin. Register that origin's `/review-auth/callback` with the provider.
   Follow the [backend operations runbook](../../backend/operations/README.md).
2. Set `_stagingOrigin` in `apps/tracker_flutter/lib/app/app_config.dart` and
   `server_name` in `staging.conf` to the corresponding approved origin and host.
   Record the resulting source revision. From the app directory run
   `flutter pub get --enforce-lockfile` and
   `flutter build web --release --no-pub --no-web-resources-cdn --dart-define=APP_ENV=staging`.
   Copy `../../deploy/web/support.html` into `build/web/`. Review that notice
   against the actual coverage and share `/support.html` with participants.
3. Store and verify the bundle's signed manifest, provenance, dependency
   inventory and checksums under the [release checklist](../../apps/tracker_flutter/RELEASE.md).
   Extract the verified bundle into a versioned, read-only release directory.
   Atomically point `/srv/the-human-record/current` at that directory. Keep
   certificates, logs and admission data outside the document root.
4. Restrict network admission to the authorized staging network. Install the
   certificate and private key at the configured paths and create the
   `participants` file with individual staging-only bcrypt credentials. Make
   the password file readable by nginx workers and writable only by operators.
   Include `staging.conf` in nginx's `http` block with standard MIME types.
   Run `nginx -t` before reloading. Keep the API reachable only over loopback.
   Send each approved participant the staging URL and their credentials through
   approved channels.

The gateway requires independent admission for the app, assets and API. It
removes the gateway Authorization header upstream. Reviewer login, roles and
sign-out use the existing same-origin browser cookie flow. Sign-out ends the
reviewer session. Remove the participant's gateway credential separately to
revoke access to the reader and assets, and revoke reviewer access at the
identity provider where applicable. Keep the gateway password out of logs and
URLs. Use sanitized availability probes and metrics for monitoring.

All responses are `no-store`. Keep CDN and upstream proxy caching disabled.
Serve the Flutter engine and fonts from the same origin and avoid installing a
caching service worker. When replacing an older deployment, verify that its
worker cleans up and that old profiles fetch current evidence. Test the deployed
CSP, content types and browser history with the supported versions before
admitting participants. Canonical records use `/records/<public-id>`. The web
bootstrap maps recognized legacy hash URLs to their corresponding paths.

## Verify and roll back

Run `bash deploy/web/test-staging.sh apps/tracker_flutter/build/web` from the repo
root after building the bundle with its support notice. The disposable test
requires nginx, curl, OpenSSL, uv, Docker (for PostgreSQL 17) and free loopback
ports 18000 and 18443. Set `T22_CHROME_BINARY` to a compatible Chromium
executable, with `chromedriver` on
`PATH` and port 9515 free, to exercise browser links and history. The rehearsal
uses a temporary certificate and synthetic admission account. Do not use them on
a shared host.

At the approved HTTPS origin verify direct API access is blocked, an unauthorized
participant receives no app or evidence, and an admitted reader receives the
expected compatibility response. Test reviewer login and revocation with the real
staging identity provider. Repeat the browser matrix in the readiness record with
clean and existing profiles. Record browser and assistive technology versions,
artifact digest, data scope and results. Complete the correction, withdrawal and
restore exercise before changing the release decision.

For a hold or incident, close admission, pause publication and revoke affected
access and records through the backend. For a bundle rollback, select the prior
verified artifact only if it still meets the API minimum and current safety
gates. Swap the release link atomically and recheck the gateway, sessions and
withdrawn links before reopening restricted access. Restoring a bundle leaves the
current server-side publication and withdrawal state in force.
