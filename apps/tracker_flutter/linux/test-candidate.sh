#!/usr/bin/env bash
# Run only on a disposable Ubuntu CI runner.
set -euo pipefail
cd "$(dirname "$0")/.."
out="${RUNNER_TEMP:?}/linux-demo-candidate"
package="$out/the-human-record_amd64.deb"
fixture="$RUNNER_TEMP/linux-upgrade-fixture.deb"
desktop=/usr/share/applications/org.thehumanrecord.tracker_flutter.desktop
binary=/usr/lib/the-human-record/tracker_flutter

export GNUPGHOME
GNUPGHOME=$(mktemp -d)
trap 'rm -rf "$GNUPGHOME"' EXIT
gpg --batch --passphrase '' --quick-generate-key 'Disposable Linux CI' ed25519 sign 1d
export LINUX_SIGNING_FINGERPRINT
LINUX_SIGNING_FINGERPRINT=$(gpg --with-colons --list-secret-keys | awk -F: '$1=="fpr" {print $10}')
bash linux/sign-candidate.sh "$out"

install_package() {
  sudo dpkg --install "$1"
  test "$(dpkg-query -W -f='${Version}' the-human-record)" = "$(dpkg-deb -f "$1" Version)"
  test -x "$binary"
  desktop-file-validate "$desktop"
  if grep -Eq '^MimeType=|^Exec=.*%[uUfF]' "$desktop"; then
    echo 'Shared links must stay in the browser.' >&2
    exit 1
  fi
}

remove_package() {
  sudo dpkg --purge the-human-record
  test ! -e "$desktop"
  test ! -e "$binary"
}

test ! -e "$binary"
dpkg --compare-versions "$(dpkg-deb -f "$fixture" Version)" lt "$(dpkg-deb -f "$package" Version)"
install_package "$fixture"
install_package "$package"
remove_package
install_package "$package"

# Deny Secret Service activation in a fresh session with no stored credentials.
export XDG_DATA_HOME="$RUNNER_TEMP/reader-data"
mkdir -p "$XDG_DATA_HOME/dbus-1/services"
cat > "$XDG_DATA_HOME/dbus-1/services/org.freedesktop.secrets.service" <<'EOF'
[D-BUS Service]
Name=org.freedesktop.secrets
Exec=/bin/false
EOF
timeout 45 xvfb-run -a dbus-run-session -- /usr/bin/python3 linux/test-desktop.py
remove_package
