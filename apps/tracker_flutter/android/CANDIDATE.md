# Android staging candidate

Use the shared [release checklist](../RELEASE.md) and capture the AAB checksum, version code, app-signing fingerprint, OS versions, devices and results in the release record. The candidate uses package `org.thehumanrecord.tracker_flutter`. CI uses Ubuntu 24.04, Temurin 21.0.13+2, the Gradle wrapper and the pinned Flutter SDK's Android toolchain versions.

## Prepare and package

1. Provision the approved HTTPS staging API and update the staging allowlist in [app_config.dart](../lib/app/app_config.dart) through code review. Enable the restricted gateway and use approved synthetic records.
2. Configure the `android-staging` GitHub environment with protected `main` access and reviewer approval. Set its variables `ANDROID_APP_LINK_HOST` to the approved staging reader hostname and `ANDROID_PLAY_CERT_SHA256` to the SHA-256 fingerprint of the **Play app-signing certificate**. Enter the fingerprint as uppercase, colon-separated bytes.
3. Set `ANDROID_KEYSTORE_BASE64`, `ANDROID_STORE_PASSWORD`, `ANDROID_KEY_ALIAS` and `ANDROID_KEY_PASSWORD` in that environment from the approved secret store. Use the Android **upload key** for the workflow. GitHub Actions verifies the AAB signature against that key and checks the packaged permissions, backup/cleartext settings, and App Links intent filter.
4. Dispatch **Android staging candidate** on `main`. Match the downloaded AAB to `SHA256SUMS`. Complete the shared candidate SBOM using the packaged contents, the resolved Dart dependency graph and the Android release runtime dependencies. Record the runtime versions with the artifact before distribution.
5. Serve the artifact's `assetlinks.json` at `https://<staging-reader-host>/.well-known/assetlinks.json` with HTTP 200, `Content-Type: application/json` and no redirects. Serve the corresponding `/records/<public-id>` browser fallback on the same host through the approved restricted gateway. Keep the well-known association file accessible for Android domain verification.
6. Upload the AAB to the Play internal track using the authorized publisher account. Confirm the Play-delivered APKs carry the approved app-signing certificate and the expected version code. Limit access to named testers.

The PR smoke job uses a disposable key and a reserved hostname to exercise the same AAB build and verification. It removes the smoke bundle after checking it. The staging workflow produces a download for the authorized release operator.

## Rehearse the Play build

| Check | Required evidence |
| --- | --- |
| Install and update | Install through Play on a clean device. Update from the previous Play-signed candidate with a lower build number. For the first candidate, retain it as the baseline and record the update gate as pending until a successor passes. Uninstall and reinstall, and confirm there is no restored evidence or reviewer session. |
| Device and accessibility | Run on representative supported Android devices and a constrained-memory emulator profile. Record the API level, RAM, ABI and device. Exercise compact layout in both orientations, system back, large text, TalkBack, app resume, process recreation and network loss. Verify navigation and recovery controls remain usable. |
| Permissions and session | Confirm the installed app requests no runtime permissions when browsing, submitting an approved synthetic correction, or opening an approved citation. Open the native review path and verify it offers the desktop browser workflow. Inspect app storage and Android logs for reviewer credentials, raw reports and restricted payloads. Verify background previews and diagnostics preserve privacy. |
| App Links | On Android 12 or newer, re-verify with `adb shell pm verify-app-links --re-verify org.thehumanrecord.tracker_flutter` and confirm the approved host is `verified` in `adb shell pm get-app-links org.thehumanrecord.tracker_flutter`. Open a canonical HTTPS record link with the app closed and again while it is running. Confirm unknown hosts, invalid IDs, queries, fragments and review routes cannot open evidence or reviewer controls. The parser accepts only HTTPS record links. |
| Withdrawal and rollback | Start with a visible synthetic record. Withdraw from a separate browser reviewer session while the Android app is active and again while it is in the background. Confirm revalidation removes the evidence, including when reopening a link. Repeat with the API unavailable and with the rollback target from the shared checklist. Verify safe guidance remains available. |

Record the observed result for each test. Keep the candidate on the internal track until the required checks and release approval are complete.
