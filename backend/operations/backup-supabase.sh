#!/usr/bin/env bash
set -euo pipefail
umask 077

# Encrypted schema-scoped backup for Supabase PostgreSQL (dumps only `evidence` and `reader`,
# skipping Supabase-managed `auth`, `storage`, `realtime`, and `vault` schemas).
# Supply libpq PG* environment/service settings (use Supavisor Session Pooler port 5432 on IPv4
# or direct db.<ref>.supabase.co:5432 on IPv6); keep credentials out of CLI arguments.
if [[ $# != 2 ]]; then
    echo 'Usage: backup-supabase.sh OUTPUT.gpg RECIPIENT_FINGERPRINT' >&2
    exit 2
fi
output=$1
recipient=$2
[[ "$recipient" =~ ^[[:xdigit:]]{40}$|^[[:xdigit:]]{64}$ ]] || { echo 'Full recipient fingerprint required' >&2; exit 2; }
[[ ! -e "$output" ]] || { echo 'Backup already exists' >&2; exit 1; }
partial=$(mktemp "${output}.partial.XXXXXXXX")
trap 'rm -f -- "$partial"' EXIT
pg_dump --format=custom --no-owner --no-acl --schema=evidence --schema=reader |
    gpg --batch --yes --trust-model always --recipient "$recipient" --encrypt --output "$partial"
ln -- "$partial" "$output"
echo 'Encrypted Supabase schema backup completed (evidence + reader).'
