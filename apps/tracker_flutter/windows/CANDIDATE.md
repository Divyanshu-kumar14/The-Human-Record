# Windows candidate

The controlled candidate is an x64 MSIX for Windows 11 build 26100 or later. Record the exact Windows releases tested before admitting devices. The package contains the Flutter runner, app-local Visual C++ runtime and registered URL launcher. The native reader opens approved citations in the system browser. Shared record links open through the approved HTTPS site. Reviewer sign-in and sessions use the supported desktop browser.

## Build and sign

The [Windows candidate workflow](../../../.github/workflows/windows-candidate.yml) uses Windows Server 2025, Visual Studio 2026 with x64 C++ tools, Windows SDK 10.0.26100.0 packaging tools, and the pinned Flutter SDK. The pull request job uses a disposable certificate and a separate demo package identity to exercise MSIX installation, update and launch. It leaves no distribution artifact.

1. Provision the restricted staging API and set the approved HTTPS origin in `lib/app/app_config.dart`. Verify projection access and the compatibility endpoint before building.
2. In the `windows-staging` GitHub environment, restrict deployment to `main` with an authorized reviewer. Set `WINDOWS_PUBLISHER` to the signing certificate's exact subject DN and `WINDOWS_TIMESTAMP_URL` to the approved HTTPS RFC 3161 timestamp service. Add `WINDOWS_SIGNING_PFX_BASE64` and `WINDOWS_SIGNING_PFX_PASSWORD` as environment secrets from the approved signing store. Preserve the `TheHumanRecord.Tracker` name and publisher across updates.
3. Dispatch **Windows candidate** on `main` and approve the staging job. Download the timestamped `TheHumanRecord-x64.msix`, checksum and Dart dependency inventory. Build number `N` maps to MSIX version `1.0.N.0`. Generate the candidate SBOM from the package and inventory, including native dependencies, and record the toolchain and build provenance.
4. On an approved test machine, verify the checksum with `Get-FileHash -Algorithm SHA256` and verify the package signature and timestamp with `signtool verify /pa /tw TheHumanRecord-x64.msix`. Use the enterprise-approved trust chain and install with `Add-AppxPackage -Path .\TheHumanRecord-x64.msix`.

[Windows MSIX packaging](https://learn.microsoft.com/en-us/windows/msix/package/create-app-package-with-makeappx-tool) · [Microsoft signing and timestamping](https://learn.microsoft.com/en-us/windows/msix/package/sign-app-package-using-signtool)

## Installed candidate sign-off

- Start from a clean Windows 11 x64 test machine. Verify Start launch, package identity, clean install, update from the previous signed build, and uninstall and reinstall. Rehearse interrupted update and backend rollback using the [shared checklist](../RELEASE.md).
- Run the reader at narrow and wide window sizes, with high display scaling, high contrast, keyboard-only input and Narrator. Check visible focus, tab order, screen-reader names and navigation from record list through evidence and sources.
- Confirm approved citations open externally and shared HTTPS links use the browser. Exercise malformed links, the browser review fallback and account revocation in the authorized web workspace. Check installed package data and logs for reviewer credentials or cached evidence.
- Withdraw a synthetic record from another authorized client while the Windows reader is open. Check removal on its next probe, after resume and reconnect, and after reopening the link. Retest the update-required state on an older build.
