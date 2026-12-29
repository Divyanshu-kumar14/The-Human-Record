#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
bundle=$(realpath "${1:?Pass the built Flutter web directory}")
test -s "$bundle/index.html"
test -s "$bundle/flutter_bootstrap.js"
test -s "$bundle/support.html"
fixture=$(mktemp -d)
cleanup() {
  if [[ -s "$fixture/nginx.pid" ]]; then
    nginx -p "$fixture/" -c nginx.conf -s quit
  fi
  if [[ -n ${backend_pid:-} ]]; then
    kill "$backend_pid" 2>/dev/null || true
    wait "$backend_pid" 2>/dev/null || true
  fi
  if [[ -n ${driver_pid:-} ]]; then
    kill "$driver_pid" 2>/dev/null || true
    wait "$driver_pid" 2>/dev/null || true
  fi
  if [[ -n ${container:-} ]]; then
    docker stop "$container" >/dev/null 2>&1 || true
  fi
  rm -rf -- "$fixture"
}
trap cleanup EXIT

origin=https://127.0.0.1:18443
openssl req -x509 -newkey rsa:2048 -noenc -days 1 -subj /CN=127.0.0.1 \
  -addext subjectAltName=IP:127.0.0.1 -keyout "$fixture/tls.key" \
  -out "$fixture/tls.crt" > "$fixture/openssl.log" 2>&1
printf 'participant:%s\n' "$(openssl passwd -6 staging-fixture-only)" > "$fixture/participants"
sed -e 's@listen 443 ssl@listen 127.0.0.1:18443 ssl@' \
  -e 's@staging-api.thehumanrecord.invalid@127.0.0.1@' \
  -e "s@/etc/nginx/the-human-record@$fixture@g" \
  -e "s@/srv/the-human-record/current@\"$bundle\"@" \
  -e 's@127.0.0.1:8000@127.0.0.1:18000@' deploy/web/staging.conf > "$fixture/staging.conf"
cat > "$fixture/nginx.conf" <<'NGINX'
pid nginx.pid;
error_log stderr warn;
events {}
http {
    include /etc/nginx/mime.types;
    client_body_temp_path client-body;
    proxy_temp_path proxy;
    fastcgi_temp_path fastcgi;
    uwsgi_temp_path uwsgi;
    scgi_temp_path scgi;
    include staging.conf;
}
NGINX

password=$(openssl rand -hex 20)
container=$(docker run --rm -d -e POSTGRES_PASSWORD="$password" -p 127.0.0.1::5432 postgres:17)
for attempt in $(seq 1 30); do
  if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then break; fi
  sleep 1
done
address=$(docker port "$container" 5432/tcp)
database="postgresql://postgres:$password@$address/postgres"
DATABASE_URL="$database" uv run --project backend --locked python -m backend.migrate
docker exec "$container" psql -v ON_ERROR_STOP=1 -U postgres -c 'CREATE ROLE human_record_review NOLOGIN'
docker exec -i "$container" psql -v ON_ERROR_STOP=1 -U postgres < backend/review/grants.sql

TRACKER_ENV=staging TRACKER_MIN_SAFE_BUILD=2 REVIEW_WEB_ORIGIN="$origin" \
  REVIEW_AUTH_MODE=introspection REVIEW_DATABASE_URL="$database?options=-crole%3Dhuman_record_review" \
  REVIEW_SESSION_KEY="$(openssl rand -base64 32)" \
  REVIEW_AUTHORIZE_URL=https://identity.invalid/authorize REVIEW_CLIENT_ID=staging-fixture \
  uv run --project backend --locked uvicorn backend.main:app \
  --host 127.0.0.1 --port 18000 --no-access-log > "$fixture/api.log" 2>&1 &
backend_pid=$!
if ! curl --fail --silent --show-error --retry 15 --retry-connrefused --retry-delay 1 \
  http://127.0.0.1:18000/healthz > /dev/null; then
  cat "$fixture/api.log" >&2
  exit 1
fi
nginx -p "$fixture/" -c nginx.conf -e stderr -t
nginx -p "$fixture/" -c nginx.conf -e stderr

request() {
  local expected=$1 route=$2
  shift 2
  local status
  status=$(curl --silent --show-error --max-time 10 --cacert "$fixture/tls.crt" \
    --dump-header "$fixture/headers" --output "$fixture/body" --write-out '%{http_code}' \
    "$@" "$origin$route")
  if [[ $status != "$expected" ]]; then
    printf 'Expected HTTP %s for %s, received %s\n' "$expected" "$route" "$status" >&2
    return 1
  fi
  grep -Eiq '^Cache-Control: no-store[[:space:]]*$' "$fixture/headers"
}

admitted=(--user participant:staging-fixture-only)
for route in / /methodology /support.html /flutter_bootstrap.js /v1/compatibility /review-auth/start /internal/v1/reviews; do
  request 401 "$route"
done
request 200 /methodology "${admitted[@]}"
cmp "$bundle/index.html" "$fixture/body"
grep -iq '^Content-Security-Policy: ' "$fixture/headers"
request 200 /records/example "${admitted[@]}"
cmp "$bundle/index.html" "$fixture/body"
request 200 /support.html "${admitted[@]}"
grep -q 'Coverage and support' "$fixture/body"
request 404 /assets/missing.js "${admitted[@]}"
request 404 /internal/queue "${admitted[@]}"
request 421 / -H 'Host: other.invalid'
request 200 /v1/compatibility "${admitted[@]}"
grep -Eiq '^X-Tracker-Environment: staging[[:space:]]*$' "$fixture/headers"
request 426 /v1/incidents "${admitted[@]}"
request 409 /v1/incidents "${admitted[@]}" -H 'X-Tracker-Build: 2' -H 'X-Tracker-Environment: demo'
request 303 /review-auth/start "${admitted[@]}"
grep -Eiq '^Set-Cookie: __Host-review_login=.*HttpOnly.*SameSite=lax.*Secure' "$fixture/headers"
request 403 /review-auth/logout "${admitted[@]}" -X POST -H 'X-Review-Workspace: 1' -H 'Origin: https://other.invalid'
request 204 /review-auth/logout "${admitted[@]}" -X POST -H 'X-Review-Workspace: 1' -H "Origin: $origin"
grep -Eiq '^Set-Cookie: __Host-review_session=.*Max-Age=0.*SameSite=strict.*Secure' "$fixture/headers"

if [[ -n ${T22_CHROME_BINARY:-} ]]; then
  chromedriver --port=9515 > "$fixture/chromedriver.log" 2>&1 &
  driver_pid=$!
  if ! curl --fail --silent --retry 5 --retry-connrefused --retry-delay 1 \
    http://127.0.0.1:9515/status > /dev/null; then
    cat "$fixture/chromedriver.log" >&2
    exit 1
  fi
  T22_BROWSER_USER=participant T22_BROWSER_PASSWORD=staging-fixture-only \
    python3 deploy/web/test-browser.py "$origin" --binary "$T22_CHROME_BINARY" --fixture-certificate
fi

# An existing browser's cached admission credentials stop working on the next request.
: > "$fixture/participants"
request 401 / "${admitted[@]}"
request 401 /v1/compatibility "${admitted[@]}"
printf 'Restricted HTTPS staging checks passed.\n'
