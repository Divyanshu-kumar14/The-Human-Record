# iOS and iPadOS staging candidate

Use the [shared release checklist](../RELEASE.md). The bundle ID is `org.thehumanrecord.tracker`. CI uses macOS 15, Xcode 26.3 and the pinned Flutter SDK. The Xcode project targets iOS 15.0 or later. Record the versions actually tested before declaring support.

## Prepare and package

1. Provision the approved staging API and update the staging HTTPS origin in [app_config.dart](../lib/app/app_config.dart) through code review. Gate the API and reader host to the staging cohort and use approved synthetic records.
2. Register the bundle ID with Associated Domains enabled. Prepare an Apple Distribution certificate and an App Store provisioning profile for the same explicit App ID and team. Configure the protected `ios-staging` GitHub environment for `main` and require an approved reviewer. Set `IOS_TEAM_ID` and `IOS_APP_LINK_HOST` as environment variables in GitHub. The host is the approved staging reader DNS name.
3. Populate the environment secrets `IOS_DISTRIBUTION_P12_BASE64`, `IOS_DISTRIBUTION_P12_PASSWORD` and `IOS_PROVISIONING_PROFILE_BASE64` from the approved secret store. The signing step uses a temporary keychain and removes signing files on exit. The signed IPA must carry the staging Associated Domains entitlement and the expected App ID.
4. Dispatch **iOS and iPadOS candidate** on `main`. Verify the downloaded IPA and association file against `SHA256SUMS`. Complete the candidate SBOM with the packaged frameworks and runtime dependencies, using the exported Dart dependency graph as an input. Keep the signed artifact and release evidence in the approved store.
5. Publish the generated `apple-app-site-association` at `https://<staging-reader-host>/.well-known/apple-app-site-association` over HTTPS with HTTP 200, JSON content type and no redirects. Keep that association file reachable for Apple's verification. Serve the browser fallback for `/records/<public-id>` at the same host through the staging gateway. Validate the association before testing links. [Apple Associated Domains documentation](https://developer.apple.com/documentation/xcode/supporting-associated-domains)
6. Have the authorized operator upload the IPA to App Store Connect for internal TestFlight. Restrict the build to the approved internal tester group and verify the bundle ID and build number in TestFlight. [Apple internal testing documentation](https://developer.apple.com/documentation/xcode/distributing-your-app-for-beta-testing-and-releases)

## Rehearse the installed TestFlight build

| Check | Required evidence |
| --- | --- |
| Compatibility and updates | Record OS, device and build on a representative supported iPhone and iPad. Install through TestFlight, update from the preceding signed build, then uninstall and reinstall. For the first signed build, retain it as the update baseline and record the update gate as pending. |
| Split-screen and accessibility | Exercise iPad split-screen and resize to a compact column while reading evidence. Check rotation on both targets, Dynamic Type, VoiceOver reading order and action labels, and focus and scroll behavior from index through detail and source attribution. |
| Links | Open a canonical HTTPS record link from a separate application on a cold launch and again while running. Check a withdrawn record link, an unapproved host, a malformed ID, a review URL, and links with query or fragment components. Only the canonical public record link may open evidence. |
| Privacy and sessions | Verify that the app-switcher preview shows the native cover while leaving an evidence view. Return to the app and check that evidence is shown only after revalidation. Verify the native reviewer entry provides the HTTPS desktop-browser route and that no reviewer credentials or drafts are stored on the device. Review diagnostics and approved citation handoff for privacy. |
| Withdrawal and rollback | Withdraw an approved synthetic record in a separate reviewer session while both a foreground and background client have it open. Reopen it after resume, reconnect and direct link navigation. Repeat against the rollback target. Confirm evidence stays hidden until compatibility and freshness checks pass. |

The pull-request job builds and launches the demo on iPhone and iPad simulators. Signed distribution, live association, VoiceOver, split-screen and the installed withdrawal rehearsal require the TestFlight build and physical devices. Record any pending gate before expanding distribution.
