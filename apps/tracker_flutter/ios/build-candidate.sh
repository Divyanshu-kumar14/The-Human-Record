#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

origin=$(sed -nE "s/^const _stagingOrigin = '(https:\/\/[^']+)';$/\1/p" lib/app/app_config.dart)
if [[ -z "$origin" || "$origin" == *.invalid || "${IOS_APP_LINK_HOST:-}" == *.invalid ]]; then
  echo 'Provision the approved staging API and iOS Universal Links hosts before signing.' >&2
  exit 1
fi
: "${IOS_PROVISIONING_PROFILE_BASE64:?Missing App Store provisioning profile}"
: "${IOS_DISTRIBUTION_P12_BASE64:?Missing Apple Distribution certificate and key}"
: "${IOS_DISTRIBUTION_P12_PASSWORD:?Missing certificate password}"
if [[ ! "${IOS_APP_LINK_HOST:-}" =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$ ]] ||
   [[ ${#IOS_APP_LINK_HOST} -gt 253 || ! "${IOS_TEAM_ID:-}" =~ ^[A-Z0-9]{10}$ ]]; then
  echo 'Set the approved app link hostname and the ten-character Apple team ID.' >&2
  exit 1
fi

umask 077
signing=$(mktemp -d "${RUNNER_TEMP:?Run on the isolated signing runner}/ios-signing.XXXXXX")
keychain="$signing/distribution.keychain-db"
settings=ios/Flutter/Candidate.xcconfig
installed_profile=
created_settings=
cleanup() {
  if [[ -n "$created_settings" ]]; then rm -f "$settings"; fi
  if [[ -n "$installed_profile" ]]; then rm -f "$installed_profile"; fi
  security delete-keychain "$keychain" 2>/dev/null || true
  rm -rf "$signing"
}
trap cleanup EXIT

printf '%s' "$IOS_PROVISIONING_PROFILE_BASE64" | base64 --decode > "$signing/profile.mobileprovision"
printf '%s' "$IOS_DISTRIBUTION_P12_BASE64" | base64 --decode > "$signing/distribution.p12"
unset IOS_PROVISIONING_PROFILE_BASE64 IOS_DISTRIBUTION_P12_BASE64
security cms -D -i "$signing/profile.mobileprovision" > "$signing/profile.plist"
profile_uuid=$(python3 -E - "$signing" "$IOS_TEAM_ID" <<'PY'
import plistlib
import sys
import uuid
from pathlib import Path

signing, team = Path(sys.argv[1]), sys.argv[2]
bundle = "org.thehumanrecord.tracker"
profile = plistlib.loads((signing / "profile.plist").read_bytes())
entitlements = profile["Entitlements"]
assert entitlements["application-identifier"] == f"{team}.{bundle}", "App ID mismatch"
assert entitlements.get("get-task-allow") is False, "Development profile"
assert "ProvisionedDevices" not in profile and not profile.get("ProvisionsAllDevices"), "Expected an App Store profile"
profile_id = str(uuid.UUID(profile["UUID"])).upper()
(signing / "export.plist").write_bytes(plistlib.dumps({
    "destination": "export",
    "manageAppVersionAndBuildNumber": False,
    "method": "app-store-connect",
    "provisioningProfiles": {bundle: profile_id},
    "signingCertificate": "Apple Distribution",
    "signingStyle": "manual",
    "teamID": team,
    "testFlightInternalTestingOnly": True,
}))
print(profile_id)
PY
)
profiles_dir="$HOME/Library/Developer/Xcode/UserData/Provisioning Profiles"
mkdir -p "$profiles_dir"
test ! -e "$profiles_dir/$profile_uuid.mobileprovision"
test ! -e "$settings"
installed_profile="$profiles_dir/$profile_uuid.mobileprovision"
cp "$signing/profile.mobileprovision" "$installed_profile"

password=$(openssl rand -hex 24)
security create-keychain -p "$password" "$keychain"
security set-keychain-settings -lut 3600 "$keychain"
security unlock-keychain -p "$password" "$keychain"
security import "$signing/distribution.p12" -k "$keychain" -f pkcs12 \
  -P "$IOS_DISTRIBUTION_P12_PASSWORD" -T /usr/bin/codesign
unset IOS_DISTRIBUTION_P12_PASSWORD
security set-key-partition-list -S apple-tool:,apple: -s -k "$password" "$keychain" >/dev/null
security list-keychains -d user -s "$keychain"

created_settings=1
cat > "$settings" <<EOF
CODE_SIGN_STYLE = Manual
CODE_SIGN_IDENTITY[sdk=iphoneos*] = Apple Distribution
CODE_SIGN_ENTITLEMENTS = Runner/Runner.entitlements
DEVELOPMENT_TEAM = $IOS_TEAM_ID
PROVISIONING_PROFILE_SPECIFIER = $profile_uuid
IOS_APP_LINK_HOST = $IOS_APP_LINK_HOST
EOF

flutter build ipa --release --no-pub --dart-define=APP_ENV=staging \
  --dart-define="IOS_APP_LINK_HOST=$IOS_APP_LINK_HOST" --export-options-plist="$signing/export.plist"

ipas=(build/ios/ipa/*.ipa)
[[ ${#ipas[@]} == 1 && -f "${ipas[0]}" ]]
ditto -x -k "${ipas[0]}" "$signing/export"
apps=("$signing/export/Payload/"*.app)
[[ ${#apps[@]} == 1 && -d "${apps[0]}" ]]
codesign --verify --deep --strict "${apps[0]}"
codesign -d --entitlements :- "${apps[0]}" > "$signing/entitlements.plist"
python3 -E - "$signing/entitlements.plist" "$IOS_TEAM_ID" "$IOS_APP_LINK_HOST" <<'PY'
import plistlib
import sys
from pathlib import Path

entitlements = plistlib.loads(Path(sys.argv[1]).read_bytes())
assert entitlements["application-identifier"] == f"{sys.argv[2]}.org.thehumanrecord.tracker"
assert not entitlements.get("get-task-allow")
assert entitlements["com.apple.developer.associated-domains"] == [f"applinks:{sys.argv[3]}"]
PY

output="$RUNNER_TEMP/ios-staging-candidate"
mkdir "$output"
cp "${ipas[0]}" "$output/tracker-staging.ipa"
printf '{"applinks":{"details":[{"appIDs":["%s.org.thehumanrecord.tracker"],"components":[{"/":"/records/*"}]}]}}\n' \
  "$IOS_TEAM_ID" > "$output/apple-app-site-association"
flutter pub deps --json > "$output/dart-dependencies.json"
cd "$output"
shasum -a 256 tracker-staging.ipa apple-app-site-association dart-dependencies.json > SHA256SUMS
