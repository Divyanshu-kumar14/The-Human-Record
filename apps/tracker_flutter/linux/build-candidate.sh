#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

case "$*" in
  --smoke) app_environment=demo ;;
  '')
    app_environment=staging
    origin=$(sed -nE "s/^const _stagingOrigin = '(https:\/\/[^']+)';$/\1/p" lib/app/app_config.dart)
    if [[ -z "$origin" || "$origin" == *.invalid ]]; then
      echo 'Configure the approved HTTPS staging origin before building a candidate.' >&2
      exit 1
    fi
    ;;
  *) echo 'Usage: linux/build-candidate.sh [--smoke]' >&2; exit 2 ;;
esac

source /etc/os-release
if [[ "$ID" != ubuntu || "$VERSION_ID" != 24.04 || "$(dpkg --print-architecture)" != amd64 ]]; then
  echo 'Build on Ubuntu 24.04 amd64.' >&2
  exit 1
fi

# Prefer the distribution toolchain over alternate SDKs on hosted runners.
export PATH="/usr/bin:$PATH" CC=clang-18 CXX=clang++-18
if [[ "$("$CC" --version)" != *"clang version 18."* ||
      "$("$CXX" --version)" != *"clang version 18."* ||
      "$(cmake --version)" != "cmake version 3.28."* ||
      "$(dpkg-deb --version)" != *"version 1.22."* ]]; then
  echo 'Use Clang 18, CMake 3.28 and dpkg-deb 1.22.' >&2
  exit 1
fi

flutter build linux --release --no-pub --dart-define="APP_ENV=$app_environment"
version=$(awk '/^version:/ {print $2}' pubspec.yaml)
dpkg --validate-version "$version"
out="${RUNNER_TEMP:?}/linux-$app_environment-candidate"
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
root="$temp/package"
name=the-human-record
app_id=$(sed -nE 's/^set\(APPLICATION_ID "([^"]+)"\)$/\1/p' linux/CMakeLists.txt)
desktop="$root/usr/share/applications/${app_id:?}.desktop"
mkdir -p "$root/DEBIAN" "$root/usr/lib" "$(dirname "$desktop")"
cp -a build/linux/x64/release/bundle "$root/usr/lib/$name"
test -x "$root/usr/lib/$name/tracker_flutter"
install -Dm644 web/icons/Icon-512.png "$root/usr/share/icons/hicolor/512x512/apps/$app_id.png"
cat > "$desktop" <<EOF
[Desktop Entry]
Type=Application
Name=The Human Record
Exec=/usr/lib/$name/tracker_flutter
Icon=$app_id
Terminal=false
Categories=Education;
EOF
desktop-file-validate "$desktop"

build_package() {
  cat > "$root/DEBIAN/control" <<EOF
Package: $name
Version: $1
Architecture: amd64
Maintainer: The Human Record <Divyanshu-kumar14@users.noreply.github.com>
Depends: libgtk-3-0t64, libstdc++6, libgl1, libegl1, liblzma5, xdg-utils, ca-certificates
Description: The Human Record reader ($app_environment)
EOF
  dpkg-deb --root-owner-group --build "$root" "$2"
}

if [[ "$app_environment" == demo ]]; then
  # Exercise package replacement using the same payload under an earlier version.
  build_package "$version~fixture" "$RUNNER_TEMP/linux-upgrade-fixture.deb"
fi
mkdir "$out"
build_package "$version" "$out/${name}_amd64.deb"
dart pub deps --json > "$out/dart-dependencies.json"
{
  "$CC" --version
  "$CXX" --version
  cmake --version
  dpkg-deb --version
} > "$out/toolchain.txt"
(cd "$out" && sha256sum "${name}_amd64.deb" dart-dependencies.json toolchain.txt > SHA256SUMS)
