#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

case "${1:-}" in
  --smoke) app_environment=demo ;;
  '') app_environment=staging ;;
  *) echo 'Usage: macos/build-candidate.sh [--smoke]' >&2; exit 2 ;;
esac

if [[ "$app_environment" == staging ]]; then
  origin=$(sed -nE "s/^const _stagingOrigin = '(https:\/\/[^']+)';$/\1/p" lib/app/app_config.dart)
  if [[ -z "$origin" || "$origin" == *.invalid ]]; then
    echo 'Configure the approved HTTPS staging origin before building a candidate.' >&2
    exit 1
  fi
  : "${MACOS_DEVELOPER_ID_P12_BASE64:?Missing Developer ID certificate and key}"
  : "${MACOS_DEVELOPER_ID_P12_PASSWORD:?Missing certificate password}"
  : "${MACOS_NOTARY_KEY_BASE64:?Missing App Store Connect key}"
  : "${MACOS_NOTARY_KEY_ID:?Missing App Store Connect key ID}"
  : "${MACOS_NOTARY_ISSUER:?Missing App Store Connect issuer ID}"
  if [[ ! "${MACOS_TEAM_ID:-}" =~ ^[A-Z0-9]{10}$ ]]; then
    echo 'Set the approved ten-character Apple team ID.' >&2
    exit 1
  fi
fi

temp=$(mktemp -d "${RUNNER_TEMP:?Run on the configured macOS runner}/macos-candidate.XXXXXX")
keychain="$temp/distribution.keychain-db"
app_pid=
cleanup() {
  if [[ -n "$app_pid" ]]; then
    kill "$app_pid" 2>/dev/null || true
    wait "$app_pid" 2>/dev/null || true
  fi
  if [[ -f "$keychain" ]]; then security delete-keychain "$keychain" 2>/dev/null || true; fi
  rm -rf "$temp"
}
trap cleanup EXIT

if [[ "$app_environment" == staging ]]; then
  (
    umask 077
    printf '%s' "$MACOS_DEVELOPER_ID_P12_BASE64" | base64 --decode > "$temp/distribution.p12"
    printf '%s' "$MACOS_NOTARY_KEY_BASE64" | base64 --decode > "$temp/notary.p8"
  )
  password=$MACOS_DEVELOPER_ID_P12_PASSWORD
  unset MACOS_DEVELOPER_ID_P12_BASE64 MACOS_DEVELOPER_ID_P12_PASSWORD MACOS_NOTARY_KEY_BASE64
fi

xcodebuild -version
sw_vers
flutter build macos --release --no-pub --dart-define="APP_ENV=$app_environment"
app="build/macos/Build/Products/Release/The Human Record.app"
executable="$app/Contents/MacOS/The Human Record"
frameworks="$app/Contents/Frameworks"
for binary in "$executable" "$frameworks/App.framework/App" "$frameworks/FlutterMacOS.framework/FlutterMacOS"; do
  lipo "$binary" -verify_arch arm64 x86_64
done

if [[ "$app_environment" == staging ]]; then
  keychain_password=$(openssl rand -hex 24)
  security create-keychain -p "$keychain_password" "$keychain"
  security set-keychain-settings -lut 3600 "$keychain"
  security unlock-keychain -p "$keychain_password" "$keychain"
  security import "$temp/distribution.p12" -k "$keychain" -f pkcs12 -P "$password" -T /usr/bin/codesign
  rm -f "$temp/distribution.p12"
  unset password
  security set-key-partition-list -S apple-tool:,apple: -s -k "$keychain_password" "$keychain" >/dev/null

  identity=$(security find-identity -v -p codesigning "$keychain" |
    awk -v team="$MACOS_TEAM_ID" 'index($0, "\"Developer ID Application: ") && index($0, "(" team ")\"") { print $2 }')
  if [[ ! "$identity" =~ ^[[:xdigit:]]{40}$ ]]; then
    echo 'Expected one valid Developer ID Application identity for the approved team.' >&2
    exit 1
  fi
  signing=(--force --sign "$identity" --keychain "$keychain" --timestamp)
  find "$frameworks" -depth \( -type d -name '*.framework' -o -type f -name '*.dylib' \) -print0 > "$temp/frameworks"
  while IFS= read -r -d '' framework; do
    codesign "${signing[@]}" --options runtime "$framework"
  done < "$temp/frameworks"
  codesign "${signing[@]}" --options runtime --entitlements macos/Runner/Release.entitlements "$app"
  codesign -dv --verbose=4 "$app" 2> "$temp/signature"
  grep -Fxq "TeamIdentifier=$MACOS_TEAM_ID" "$temp/signature"
fi

codesign --verify --deep --strict "$app"
codesign -d --entitlements - --xml "$app" > "$temp/entitlements.plist"
python3 -E - "$app/Contents/Info.plist" "$temp/entitlements.plist" <<'PY'
import plistlib
import sys
from pathlib import Path

info, entitlements = [plistlib.loads(Path(path).read_bytes()) for path in sys.argv[1:]]
assert info["CFBundleIdentifier"] == "org.thehumanrecord.tracker", "App ID mismatch"
assert entitlements == {
    "com.apple.security.app-sandbox": True,
    "com.apple.security.network.client": True,
}, f"Unexpected release entitlement keys: {sorted(entitlements)}"
PY

if [[ "$app_environment" == demo ]]; then
  "$executable" > "$temp/launch.log" 2>&1 &
  app_pid=$!
  sleep 4
  if ! kill -0 "$app_pid" 2>/dev/null; then
    tail -n 20 "$temp/launch.log"
    exit 1
  fi
  echo "macOS release launched on $(uname -m)."
  exit 0
fi

out="$RUNNER_TEMP/macos-staging-candidate"
mkdir "$temp/image" "$out"
ditto "$app" "$temp/image/$(basename "$app")"
dmg="$out/TheHumanRecord-macOS.dmg"
hdiutil create -srcfolder "$temp/image" -volname 'The Human Record' -format UDZO "$dmg"
codesign "${signing[@]}" "$dmg"
codesign --verify --strict "$dmg"
xcrun notarytool submit "$dmg" --key "$temp/notary.p8" --key-id "$MACOS_NOTARY_KEY_ID" \
  --issuer "$MACOS_NOTARY_ISSUER" --wait --timeout 20m --output-format json > "$out/notarization.json"
if ! python3 -E -c 'import json, sys; sys.exit(json.load(sys.stdin)["status"] != "Accepted")' < "$out/notarization.json"; then
  cat "$out/notarization.json" >&2
  exit 1
fi
xcrun stapler staple "$dmg"
xcrun stapler validate "$dmg"
spctl --assess --type open --context context:primary-signature --verbose=2 "$dmg"
spctl --assess --type execute --verbose=2 "$app"
dart pub deps --json > "$out/dart-dependencies.json"
(cd "$out" && shasum -a 256 TheHumanRecord-macOS.dmg > SHA256SUMS)
