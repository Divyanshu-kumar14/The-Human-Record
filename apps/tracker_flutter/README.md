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

For example, a local web build can select `--dart-define=APP_ENV=demo --dart-define=API_ORIGIN=http://127.0.0.1:8000`. Update the environment's approved origin in `lib/app/app_config.dart` when its actual service is assigned. The demo reader loads the fictional dataset from [the shared contract](../../contracts/README.md). Staging and production show an unavailable state until the public service is connected.

## Reader demo

Run `flutter run --dart-define=APP_ENV=demo`. Search the public index or filter by area, year, harm, support and contention. Open a record to review each estimate, its qualifiers, source versions and revisions. On web, use `/#/records/r_4q8k3m7p2c9t6d5x` for the disagreement example and `/#/records/r_2j5w7q9h3t6k8m4n` for withdrawal.

## Smoke builds

GitHub Actions runs the shared checks and builds each demo target independently. The web job also verifies that a staging release build fails when given the production origin. Device and browser validation belongs to the demo and release checklists.

| Target | Workstation or runner | Command and artifact |
| --- | --- | --- |
| Web | Ubuntu 24.04 in CI | `flutter build web --release --dart-define=APP_ENV=demo` → `build/web/` |
| Android | Ubuntu 24.04 in CI, Java 21, Android SDK API 36, NDK 28.2.13676358 | `flutter build apk --debug --dart-define=APP_ENV=demo` → `build/app/outputs/flutter-apk/app-debug.apk` |
| Linux x86_64 | Ubuntu 24.04 in CI with clang, CMake, Ninja, pkg-config, GTK 3 and the C++ development libraries | `flutter build linux --release --dart-define=APP_ENV=demo` → `build/linux/x64/release/bundle/` |
| iOS/iPadOS and macOS | macOS with Xcode and target signing provisioning | Setup and target-specific smoke builds belong to the native release tasks |
| Windows | Windows with Visual Studio and the Desktop development with C++ workload | Setup and target-specific smoke builds belong to the native release task |

The Linux workflow archives its bundle as a tarball to preserve executable permissions. The Android smoke artifact is a debug APK.
