# Shared release checklist

Use this checklist for each candidate in T17–T22. Record the commit, package build, API version, environment, runner image and installed SDK versions in the release record. Keep the signed artifacts, their checksums, the SBOM, and test evidence together in the approved release store.

## Build and deployment

- Use Flutter 3.50.4 and Dart 3.14.4 with the checked-in lockfile. The shared workflow runs on Ubuntu 24.04. Android uses Gradle 9.5.0 and Temurin 21.0.13+2. Pin the target-specific SDKs and toolchains in each candidate workflow and record the versions and runner image revision used for signing.
- Increment the package build in `pubspec.yaml` and `trackerBuild` together. The CI check verifies they match. The API has its own major version, currently `1`, and a separately versioned [reader contract](../../contracts/reader.openapi.json). Keep old builds supported only while they pass the contract and safety checks for the deployment.
- Pair the app's `APP_ENV` with the backend's `TRACKER_ENV` and approved HTTPS origin. The checked-in `.invalid` origins are placeholders. Provision the exact hosts before building candidates. Use separate gateways, data, identity clients and accounts for demo, staging and production. The environment header is a compatibility signal. Enforce admission and authorization at the gateway and backend.
- Preflight `GET /v1/compatibility` in the target environment. It returns `api_version`, `environment` and `minimum_build`. The server requires the client build and environment on evidence, corrections and versioned review endpoints. A missing or old build gets HTTP 426. A mismatched environment gets HTTP 409. Missing compatibility markers or an incompatible API hide live data in the current client.
- Keep `TRACKER_MIN_SAFE_BUILD` at a known safe build, at least `2`. Raise it only after the signed update is available on the affected channels or if a safety incident requires immediate denial. Verify an older installation gets the update state and can still read static methodology and recovery guidance. Retest review roles, sign-out and revocation with the current build.
- Preserve the compatibility headers and `Cache-Control: no-store` at the gateway. Verify both through the deployed origin. Deny legacy `/internal/` routes at ingress and admit only the versioned `/internal/v1/` review routes. Browser sign-in uses the same HTTPS origin and the existing `/review-auth/` routes.
- Use the approved secret store for signing keys and certificates. Verify the signature, identity, checksum and channel against the installed candidate. Generate an SPDX or CycloneDX SBOM from the actual candidate and include its native components. The shared workflow exports the full Dart dependency graph, with dependency types, as an input to the candidate SBOM.

## Target sign-off

| Target | Runner and restricted channel | Candidate evidence |
| --- | --- | --- |
| Android | Ubuntu 24.04. Sign the AAB with the approved upload key and use Play App Signing on the internal track. | Follow the [Android candidate runbook](android/CANDIDATE.md) for package and link verification, installation, updates, device coverage and withdrawal. |
| iOS and iPadOS | macOS 15 with Xcode 26.3. Use the approved distribution identity and provisioning profile on internal TestFlight. | Follow the [iOS and iPadOS candidate runbook](ios/CANDIDATE.md) for entitlements, Universal Links, app-switcher privacy, resume, split-screen and VoiceOver. |
| Windows | Windows Server 2025 with Visual Studio 2026 and Windows SDK 10.0.26100.0 packaging tools. Sign and timestamp MSIX for controlled distribution. | Follow the [Windows candidate runbook](windows/CANDIDATE.md) for publisher and trust chain, supported Windows versions, keyboard access and withdrawal. |
| macOS | macOS 15 with Xcode 26.3. Sign with the approved Developer ID, notarize the universal DMG and verify Gatekeeper. | Follow the [macOS candidate runbook](macos/CANDIDATE.md) for installation, updates, external links, keyboard access, VoiceOver and withdrawal. |
| Linux | Ubuntu 24.04 amd64. Build the Debian package with Clang 18, CMake 3.28 and dpkg 1.22. Sign its checksum manifest with the approved OpenPGP key. | Follow the [Linux candidate runbook](linux/CANDIDATE.md) for installation, updates, Orca, missing keyring, browser links and revocation. |
| Web | Ubuntu 24.04. Promote the immutable, signed provenance-backed bundle to a restricted HTTPS origin. | Follow the [web staging runbook](../../deploy/web/README.md) for deployed integrity, browser links, session controls and rollback. Record public release evidence in the [readiness runbook](../../docs/PUBLIC-READINESS.md). |

Record exact supported OS versions, architectures, devices and browsers from candidate testing before approving distribution. Hold a target if signing, store admission, or any required check fails. The workspace fallback is the supported HTTPS desktop browser.

## Installed candidate rehearsal

- Install on a clean supported device, update from the preceding supported build, and uninstall and reinstall. Verify a failed or interrupted update can be recovered while preserving safe settings and clearing stale evidence. Check that unsupported OS versions and facilities lead to the documented fallback.
- Open canonical app links from an external application. Exercise unsupported and malformed routes and off-origin links. Launch an approved citation through the system browser and verify the handoff contains only the approved URL. Verify app and API logs, crash reports and background previews contain no protected content or credentials.
- On native builds, open the review route and verify the app provides browser guidance without signing in or writing a reviewer session to device storage. In the HTTPS desktop browser, verify the Secure, HttpOnly session cookie and server-side provider checks. Revoke the session from a separate operator session, then verify the next poll or write clears reviewer drafts and receipts and prevents further privileged reads and writes.
- Withdraw a synthetic record from a separate authorized session. Verify evidence disappears from open readers after revalidation, on resume, after reconnect and after reopening a shared link. Check that the offline reader hides previous evidence and still offers static methodology and correction guidance.
- Rehearse rollback behind the target gateway. Before a backend rollback, block legacy review routes and close correction intake at the gateway until the compatibility policy has been verified on the restored backend. Route the current client to the rollback version and verify it hides evidence on missing or incompatible markers, refuses privileged operations, and retains recovery guidance. Verify the minimum safe build remains enforceable. Restore normal ingress and intake only after the contract, revocation and withdrawal checks pass again.

Archive the sign-off with the candidate evidence before expanding distribution.
