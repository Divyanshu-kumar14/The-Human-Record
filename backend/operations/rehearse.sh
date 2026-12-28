#!/usr/bin/env bash
# A disposable synthetic-only PostgreSQL 17 cluster and isolated GPG keyring.
set -euo pipefail
cd "$(dirname -- "$0")/../.."
umask 077
work=$(mktemp -d)
container=''
cleanup() {
    if [[ -n "$container" ]]; then docker stop "$container" >/dev/null 2>&1 || true; fi
    gpgconf --homedir "$work/gnupg" --kill all >/dev/null 2>&1 || true
    rm -rf -- "$work"
}
trap cleanup EXIT
password=$(python3 -c 'from secrets import token_hex; print(token_hex(20))')
container=$(docker run --pull=never --rm -d -e POSTGRES_PASSWORD="$password" -p 127.0.0.1::5432 postgres:17)
for attempt in $(seq 1 30); do
    if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then break; fi
    sleep 1
done
address=$(docker port "$container" 5432/tcp)
export PYTHONDONTWRITEBYTECODE=1
export TEST_DATABASE_URL="postgresql://postgres:$password@$address/postgres"
if [[ ${1:-} == --suite ]]; then
    unset DEMO_BACKUP_DIR DEMO_BACKUP_RECIPIENT
    uv run --project backend --locked python -m unittest discover -s backend/tests -v
    exit
fi
export GNUPGHOME="$work/gnupg" DEMO_BACKUP_DIR="$work" DEMO_CONTAINER="$container"
mkdir -m 700 "$GNUPGHOME" "$work/bin"
gpg --batch --pinentry-mode loopback --passphrase '' --quick-generate-key 'Synthetic rehearsal' default default 1d >/dev/null 2>&1
DEMO_BACKUP_RECIPIENT=$(gpg --batch --with-colons --list-keys | awk -F: '$1=="fpr" && !seen++ {print $10}')
export DEMO_BACKUP_RECIPIENT
# Use the matching PostgreSQL clients inside the disposable cluster.
for tool in pg_dump pg_restore psql createdb; do
    cat > "$work/bin/$tool" <<'WRAPPER'
#!/usr/bin/env bash
exec docker exec -i "$DEMO_CONTAINER" "$(basename "$0")" -U postgres "$@"
WRAPPER
    chmod +x "$work/bin/$tool"
done
export PATH="$work/bin:$PATH"
uv run --project backend --locked python -m unittest \
    backend.tests.test_review_api.ReviewAPITests.test_demo_fixture_lifecycle_and_quarantined_restore -v
