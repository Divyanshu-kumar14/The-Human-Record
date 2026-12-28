#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 || ! $2 =~ ^[a-z][a-z0-9_]{0,62}$ ]]; then
    echo 'Usage: restore.sh BACKUP.gpg NEW_DATABASE_NAME' >&2
    exit 2
fi
archive=$1
target=$2
script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
# Must be an isolated recovery cluster. Existing database names are rejected.
createdb --template=template0 "$target"
psql -X --dbname "$target" --set ON_ERROR_STOP=1 --set target="$target" <<'SQL'
REVOKE CONNECT ON DATABASE :"target" FROM PUBLIC;
SQL
gpg --batch --decrypt "$archive" |
    pg_restore --dbname "$target" --single-transaction --exit-on-error --no-owner --no-acl
psql -X --dbname "$target" --set ON_ERROR_STOP=1 --single-transaction --file=- < "$script_dir/quarantine.sql"
echo 'Restore quarantined. Keep access disabled until withdrawal reconciliation and fresh approval.'
