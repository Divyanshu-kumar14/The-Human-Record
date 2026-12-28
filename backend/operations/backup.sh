#!/usr/bin/env bash
set -euo pipefail
umask 077

# Use libpq PG* environment/service configuration; keep credentials out of arguments.
if [[ $# != 2 ]]; then
    echo 'Usage: backup.sh OUTPUT.gpg RECIPIENT_FINGERPRINT' >&2
    exit 2
fi
output=$1
recipient=$2
[[ "$recipient" =~ ^[[:xdigit:]]{40}$|^[[:xdigit:]]{64}$ ]] || { echo 'Full recipient fingerprint required' >&2; exit 2; }
[[ ! -e "$output" ]] || { echo 'Backup already exists' >&2; exit 1; }
partial=$(mktemp "${output}.partial.XXXXXXXX")
trap 'rm -f -- "$partial"' EXIT
pg_dump --format=custom --no-owner --no-acl |
    gpg --batch --yes --trust-model always --recipient "$recipient" --encrypt --output "$partial"
# Publish only a complete encrypted archive; never overwrite an earlier backup.
ln -- "$partial" "$output"
echo 'Encrypted backup completed.'
