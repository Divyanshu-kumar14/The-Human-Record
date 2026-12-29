# Reviewer API

T09 provides online reviewer operations. The Flutter workspace can consume the FastAPI OpenAPI schema at `/openapi.json`.

## Provision access

Apply the migrations, create the PostgreSQL group `human_record_review`, and apply [grants.sql](grants.sql) as the schema owner. Give the review service a dedicated login inheriting this group and set `REVIEW_DATABASE_URL` to its DSN. Extraction continues to use its existing, restricted database role. Use separate deployment credentials for these services.

Configure a managed OAuth 2.0 provider that supports access-token introspection with live session revocation. The designated desktop/web application must use its own client ID, audience and scope. Configure HTTPS, MFA, unique human operator identities, short-lived access tokens (up to 15 minutes), and the provider's confidential introspection client.

| Environment variable | Meaning |
| --- | --- |
| `REVIEW_INTROSPECTION_URL` | HTTPS introspection endpoint |
| `REVIEW_INTROSPECTION_AUTHORIZATION` | Secret authorization header for introspection (for example Basic client credentials supplied by the secret manager) |
| `REVIEW_ISSUER` | Exact trusted issuer |
| `REVIEW_AUDIENCE` | Exact reviewer API audience |
| `REVIEW_CLIENT_ID` | Designated reviewer application OAuth client |

The introspection response must include `active`, `iss`, `aud`, `client_id`, `sub`, `exp`, scope containing `review:workspace`, and `amr` containing `mfa`. The provider must report revoked sessions as inactive immediately and attest actual MFA. Every request introspects the bearer access token over TLS. A missing configuration, provider failure or incomplete assertion denies access. The desktop browser uses a server-managed session. Native apps use the browser workflow and hold no reviewer credentials.

Direct clients of `/internal/v1/` send their `Authorization` header alongside `X-Tracker-Build` and `X-Tracker-Environment`. Use the actual client build and deployment environment. The [shared release checklist](../../apps/tracker_flutter/RELEASE.md) describes the compatibility policy and rollback procedure.

## Desktop browser deployment

Serve the Flutter web build over HTTPS at a single origin. Route `/internal/*` and `/review-auth/*` to the reviewer API and serve the reader and reviewer hash routes from the Flutter build. Configure the managed provider for Authorization Code with PKCE and the exact redirect URI `<origin>/review-auth/callback`.

| Variable | Purpose |
| --- | --- |
| `REVIEW_WEB_ORIGIN` | HTTPS web origin, without path or trailing slash |
| `REVIEW_AUTHORIZE_URL` | HTTPS provider authorization endpoint |
| `REVIEW_TOKEN_URL` | HTTPS provider token endpoint |
| `REVIEW_TOKEN_AUTHORIZATION` | Confidential client authorization header from the secret manager |

The initial login state and verifier are stored server-side and tied to a short-lived HttpOnly login cookie. The callback exchanges the authorization code, verifies the token through introspection and issues an opaque Secure, HttpOnly, SameSite session cookie. Workspace requests require the same-origin workspace header and mutations require the exact configured Origin. Session tokens stay server-side and all requests revalidate reviewer access. The bounded session registry is process-local, so deploy a single reviewer API process for T10. Restarting it requires a new sign-in.

Disable callback query logging at the reverse proxy and API (for example, Uvicorn `--no-access-log`) to keep authorization codes out of logs. Disable caching for review routes and use a restrictive content security policy appropriate for the Flutter build. Test with the managed identity provider before provisioning real reviewers.

Bootstrap the first administrator using the schema owner and the provider's verified immutable subject. Set a bounded expiry and record the bootstrap in the operator's access register. Administrators can then provision or revoke scoped roles using `POST /internal/v1/review-access` with the expected grant version. A change rotates the grant version and invalidates approvals by that actor. Set the active editorial policy via `POST /internal/v1/review-policy` using an approved, effective policy version. This rotates the policy generation and forces re-review. Reviewers cannot administer access or policy. Publisher authority is reserved for T11. Worker authorization remains limited to worker database grants.

## Review workflow

- `GET /internal/v1/reviews` returns bounded priority-ordered pages. Pass the returned `next` cursor fields for the next page. Safety, source changes and corrections precede ordinary claims.
- `GET /internal/v1/reviews/{claim_id}` returns the structured draft, safe eligible excerpts, exact revision and version references, match candidates, claim-level preview, independent assessment/attribution fields, blockers and review status.
- `POST /internal/v1/claims/{claim_id}/revisions` creates an immutable draft revision. Omit `evidence` to carry existing links forward, or supply the complete replacement set of exact span IDs and relationships. Older versions retain their evidence.
- Matching, lineage, assessment, attribution, merge/split and flag routes expose T08 operations through authenticated review. Adding a safety or correction flag blocks approval until resolved and requires secondary review thereafter.
- Every write requires a fresh UUID in the `Idempotency-Key` header. Reuse only for the identical request. If confirmation is interrupted, query `GET /internal/v1/receipts/{key}` using the same actor and currently authorized role. A receipt and its write commit together. A conflict requires refreshing the candidate before making a new decision.
- Versioned writes carry the exact `revision`, `input_hash` and `preview_hash` from the detail response. Decisions also carry `expected_decision` (null for the first decision). Hold decisions require a controlled `next_action`. Reasons are controlled codes so the audit record contains no raw excerpts, user-supplied free text, tokens or credentials.

A primary approval binds the exact current claims, membership and incident revisions, evidence links and source/citation eligibility, model-run references, assessment and attribution references, flags, editorial policy generation and claim-level preview hash. A revised claim, reviewed attribution, dispute or safety/correction history requires a distinct secondary reviewer. An explicit request for secondary review also enforces that requirement. Revoked or expired grants, changed inputs, unresolved flags and missing evidence invalidate eligibility. Reviewers must confirm all candidate fields for privacy and faithful interpretation.

T11 must recompute `candidate` and `approval_status` inside its publication transaction, verify current publisher authority and enforce all final projection, citation, privacy and pause checks. Each included claim needs eligible approval and the final projection must match approved preview inputs. The T09 preview is an internal claim-level candidate. Final public projection serialization, publication/withdrawal and their cache behavior are T11 deliverables.

Run the backend suite with a disposable PostgreSQL 17 database as documented in the [backend README](../README.md). Tests use synthetic data and an introspection response stub, with the actual restricted reviewer database grants. Live identity-provider validation and credential provisioning require a configured managed provider.

T11 adds publication, emergency withdrawal and the read-only reader projection. See [publication setup](../publication/README.md) for separate reader credentials, editorial metadata, pause controls and reconciliation.

See the [multilingual evidence rehearsal](translations.md) for qualified private review of Spanish and French fictional evidence pairs.
