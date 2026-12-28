# macOS candidate

The controlled candidate is a universal disk image for Apple Silicon and Intel. CI builds and launches the demo app on both macOS 15 architectures with Xcode 26.3. The project deployment target is macOS 12.0. Admit only OS versions and architectures recorded in the signed-candidate rehearsal.

The release app uses App Sandbox and outbound networking. Approved citations open in the system browser, and shared record links stay on the approved HTTPS site. Reviewers authenticate in the supported desktop browser. The native reader never receives reviewer credentials.

## Sign and notarize

1. Provision the restricted staging API and set the approved HTTPS origin in `lib/app/app_config.dart`. Verify the reader and compatibility endpoint before building.
2. Set `MACOS_TEAM_ID`, `MACOS_NOTARY_KEY_ID`, and `MACOS_NOTARY_ISSUER`. Supply the approved Developer ID Application identity through `MACOS_DEVELOPER_ID_P12_BASE64` and `MACOS_DEVELOPER_ID_P12_PASSWORD`. Supply the approved team App Store Connect key through `MACOS_NOTARY_KEY_BASE64`.
3. In an approved private release repository, configure those variables and secrets in the protected `macos-staging` environment. Restrict deployment to `main` with a required reviewer. Dispatch the [macOS candidate workflow](../../../.github/workflows/macos-candidate.yml) on `main` and approve the staging job. Workflow artifacts are accessible to repository readers. From a public repository, use an isolated release Mac with Xcode 26.3 and supply the same settings from the approved secret store. Set `RUNNER_TEMP` to a private temporary directory, run `flutter pub get --enforce-lockfile` and `bash macos/build-candidate.sh` from `apps/tracker_flutter`, and move the output directory `macos-staging-candidate` to the approved release store.
4. On a clean Mac, run `shasum -a 256 -c SHA256SUMS`, `xcrun stapler validate TheHumanRecord-macOS.dmg`, and `spctl --assess --type open --context context:primary-signature TheHumanRecord-macOS.dmg`. Mount the DMG and copy the app to Applications before launching.

[Apple’s macOS packaging guide](https://developer.apple.com/documentation/xcode/packaging-mac-software-for-distribution) · [Apple’s notarization guide](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)

Retain the notarization result, checksum and Dart dependency inventory with the signed DMG. Generate the SBOM from the packaged app and inventory, including native libraries.

The release Mac needs the intermediate certificate that issued the Developer ID identity in its keychain search path. Install the matching Apple intermediate with default trust if the release host lacks it. [Apple’s certificate authority](https://www.apple.com/certificateauthority/)

## Installed candidate sign-off

- On each admitted macOS release and architecture, verify clean installation, Gatekeeper with an offline stapled download, update over the preceding signed build, and removal and reinstall. Preserve the bundle ID across updates and record the exact checksums.
- Resize the window and test keyboard-only navigation, visible focus, VoiceOver, and the list-to-evidence and source navigation paths. Verify approved citations open in the external browser. Exercise malformed links and the browser review fallback.
- In the authorized browser workspace, change a reviewer’s role or revoke their session and verify reads and writes are denied on revalidation. Inspect native app data and logs for reviewer credentials or persisted evidence.
- Withdraw a synthetic record from another authorized client. Confirm it disappears from the open reader on refresh and after resume, reconnect and reopening the link. Rehearse backend rollback and obsolete-client behavior using the [shared release checklist](../RELEASE.md).
