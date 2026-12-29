# Flutter client

Use Flutter 3.50.4 with Dart 3.14.4. Both versions are exact constraints in `pubspec.yaml`, and `pubspec.lock` pins the packages. Run the commands below from `apps/tracker_flutter`.

```sh
flutter pub get --enforce-lockfile
dart format --output=none --set-exit-if-changed lib test
flutter analyze --no-pub
flutter test --no-pub
```

The reader entry point is in `lib/features/reader`. The reviewer module boundary is `lib/features/review`. Build configuration is shared in `lib/app`.

## Build environment

`APP_ENV` selects an environment at compile time and defaults to `demo`. The configured service names are reserved placeholders until the deployment assigns its origins. The checked-in origins are distinct for each environment, and the compiler rejects a cross-environment override. Supply only public build configuration to `--dart-define`.

| Environment | Default API origin | Local override |
| --- | --- | --- |
| `demo` | `https://demo-api.thehumanrecord.invalid` | `http://127.0.0.1:8000` for local web or Linux, or `http://10.0.2.2:8000` on the Android emulator |
| `staging` | `https://staging-api.thehumanrecord.invalid` | Uses its approved staging origin |
| `production` | `https://api.thehumanrecord.invalid` | Uses its approved production origin |

Assign the actual environment's approved HTTPS origin in `lib/app/app_config.dart` before deploying. The private demo gateway must restrict both the client and `/v1/*` to approved participants, including native traffic through an approved private network or authenticated gateway. Host the web build and proxy `/v1/*` on the same approved origin. The reader never requests the internal review API or sends review credentials. Keep the API's `Cache-Control: no-store` and `Referrer-Policy: no-referrer` headers through the gateway.

## Reader demo

Provision the publication database and methodology using [the publication service](../../backend/publication/README.md) and release approved synthetic records. For local Linux development use `flutter run -d linux --dart-define=APP_ENV=demo --dart-define=API_ORIGIN=http://127.0.0.1:8000`. For the Android emulator use `http://10.0.2.2:8000` in a debug build. For local web, serve the built files and proxy `/v1/*` through a single local origin at `http://127.0.0.1:8000`. The normal app requests only live projections, and a missing or restricted API produces an unavailable state. The fictional contract dataset remains a test fixture.

Search and filter the public index by area, year, harm, support and contention. Requests fetch at most 20 records, using server-bound cursors. Open a record to see estimates separately with reviewed source references, optional approved links and revisions. Deep links use opaque public record IDs returned by the index. A withdrawn ID returns a neutral withdrawn state.

The reader revalidates on navigation, foreground resume and a 20-second foreground probe, including reconnection after an outage. Pending or failed refreshes hide prior records. Only one page and the current detail are retained in memory. Static reading and correction guidance remains available offline. A previously loaded methodology is labeled as unconfirmed when the service cannot validate it.

## Smoke builds

GitHub Actions runs the shared checks and builds each demo target independently. The web job also verifies that a staging release build fails when given the production origin. Follow the [shared release checklist](RELEASE.md) for signed candidates, device and browser validation, and rollback.

| Target | Workstation or runner | Command and artifact |
| --- | --- | --- |
| Web | Ubuntu 24.04 in CI | `flutter build web --release --dart-define=APP_ENV=demo` → `build/web/` |
| Android | Ubuntu 24.04 in CI, Java 21, Android SDK API 36, NDK 28.2.13676358 | `flutter build apk --debug --dart-define=APP_ENV=demo` → `build/app/outputs/flutter-apk/app-debug.apk` |
| Linux amd64 | Ubuntu 24.04 with Clang 18, CMake 3.28, Ninja, pkg-config, GTK 3 and dpkg 1.22 | `linux/build-candidate.sh --smoke` builds the release bundle and Debian demo package. See the [Linux runbook](linux/CANDIDATE.md) for prerequisites and signing. |
| iOS/iPadOS | macOS 15 with Xcode 26.3 in CI | `flutter build ios --debug --simulator --dart-define=APP_ENV=demo`. See the [candidate runbook](ios/CANDIDATE.md) for signed builds. |
| macOS | macOS 15 on Apple Silicon and Intel with Xcode 26.3 in CI | `flutter build macos --release --dart-define=APP_ENV=demo` → `build/macos/Build/Products/Release/`. See the [candidate runbook](macos/CANDIDATE.md) for signed builds. |
| Windows x64 | Windows Server 2025 with Visual Studio 2026 and the C++ desktop workload | `flutter build windows --release --dart-define=APP_ENV=demo` → `build/windows/x64/runner/Release/`. See the [candidate runbook](windows/CANDIDATE.md) for signed MSIX builds. |

The Linux workflow archives its bundle as a tarball to preserve executable permissions. The Android smoke artifact is a debug APK.
