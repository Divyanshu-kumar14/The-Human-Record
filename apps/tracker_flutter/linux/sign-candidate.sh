#!/usr/bin/env bash
set -euo pipefail

cd "${1:?Provide the candidate output directory}"
fingerprint=${LINUX_SIGNING_FINGERPRINT:?Set the approved OpenPGP fingerprint}
[[ "$fingerprint" =~ ^[[:xdigit:]]{40}$ ]] || exit 2
sha256sum --check --strict SHA256SUMS
gpg --batch --local-user "$fingerprint" --detach-sign SHA256SUMS
keyring=$(mktemp)
trap 'rm -f "$keyring"' EXIT
gpg --batch --export "$fingerprint" > "$keyring"
gpgv --keyring "$keyring" SHA256SUMS.sig SHA256SUMS
