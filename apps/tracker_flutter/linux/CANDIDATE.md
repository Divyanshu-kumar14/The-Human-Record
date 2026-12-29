# Linux candidate

| Target | Automated coverage | Release evidence required |
| --- | --- | --- |
| Ubuntu 24.04 LTS amd64 | Flutter release demo, disposable signature, Debian package install, upgrade fixture, purge, reinstall, Xvfb keyboard and AT-SPI checks with Secret Service disabled | Signed staging package on the approved desktop image, previous signed build, Orca and live API rehearsal |

The native app is a reader. Shared HTTPS record links and reviewer sign-in stay in the approved desktop browser. The package registers a launcher without a URL handler. Use the browser on other distributions or architectures.

## Build and sign

Use an isolated Ubuntu 24.04 amd64 release machine with the [shared release toolchain](../RELEASE.md), the distribution versions of Clang 18, CMake 3.28 and dpkg 1.22, and a clean checkout of the approved commit. Provision the approved staging origin in `lib/app/app_config.dart` before building. Run from `apps/tracker_flutter`.

```sh
sudo apt-get install clang clang-18 cmake ninja-build pkg-config libgtk-3-dev libstdc++-12-dev desktop-file-utils gnupg
export RUNNER_TEMP="$(mktemp -d)"
flutter pub get --enforce-lockfile
linux/build-candidate.sh
export LINUX_SIGNING_FINGERPRINT='<approved primary key fingerprint>'
bash linux/sign-candidate.sh "$RUNNER_TEMP/linux-staging-candidate"
```

Use the approved signing agent with the current release key. Keep private key material outside the checkout and artifacts. The detached signature covers `SHA256SUMS`, which binds the package, Dart inventory and toolchain report. Retain the entire staging output directory, the SBOM including native libraries, commit, image revision and test evidence in the approved release store.

For the demo, set a fresh `RUNNER_TEMP` and pass `--smoke` to the build script. The [Linux smoke job](../../../.github/workflows/flutter-smoke.yml) runs on a disposable runner. It replaces the system package and purges it after testing. Its upgrade fixture has an earlier version and the same demo payload.

## Verify and install

On a clean target, provision a dedicated keyring independently with only the approved public key. Confirm the fingerprint, expiry and revocation status with the release owner. Check the expected build and staging channel against the release record. Run from the downloaded directory and stop on any failure.

```sh
set -e
gpgv --keyring /etc/the-human-record/release.gpg SHA256SUMS.sig SHA256SUMS
sha256sum --check --strict SHA256SUMS
dpkg-deb --show ./the-human-record_amd64.deb
sudo apt-get install ./the-human-record_amd64.deb
dpkg-query -W the-human-record
gtk-launch org.thehumanrecord.tracker_flutter
```

## Installed candidate sign-off

- Record the exact Ubuntu image, kernel, desktop session, architecture, browser, Orca version and package build. Verify launch from the application menu, purge and reinstall. Repeat verification and installation over the preceding signed package. Check that removal clears the executable, icon and launcher.
- With Orca enabled, traverse the records, filters, details, methodology and corrections using only the keyboard. Check focus indication and reading order at narrow and wide sizes. Open an approved citation in the external browser and confirm it carries no session credentials. Check rejected URL schemes and the shared HTTPS record fallback.
- Repeat with a locked or missing keyring. Confirm reader access, absence of native sign-in and absence of reviewer credentials in app data. In the HTTPS workspace revoke the device session from a second operator session. Check the next read and write are denied, drafts clear and fresh sign-in is required.
- Follow the [installed rehearsal](../RELEASE.md#installed-candidate-rehearsal) for cross-client correction, withdrawal while disconnected, reconnect, and API rollback. Hold distribution until all target checks pass.
