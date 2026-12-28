#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

case "${1:-}" in
  demo) ;;
  staging)
    origin=$(sed -nE "s/^const _stagingOrigin = '(https:\/\/[^']+)';$/\1/p" lib/app/app_config.dart)
    if [[ -z "$origin" || "$origin" == *.invalid || "${ANDROID_APP_LINK_HOST:-}" == *.invalid ]]; then
      echo 'Provision the approved staging API and Android App Links hosts before signing.' >&2
      exit 1
    fi
    ;;
  *)
    echo 'Specify demo for a disposable build or staging for the restricted candidate.' >&2
    exit 1
    ;;
esac

: "${ANDROID_KEYSTORE:?Missing Android signing keystore}"
: "${ANDROID_STORE_PASSWORD:?Missing Android signing store password}"
: "${ANDROID_KEY_ALIAS:?Missing Android signing key alias}"
: "${ANDROID_KEY_PASSWORD:?Missing Android signing key password}"
: "${ANDROID_APP_LINK_HOST:?Missing Android App Links host}"
if [[ ! "$ANDROID_APP_LINK_HOST" =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$ ]] ||
   [[ ${#ANDROID_APP_LINK_HOST} -gt 253 ]]; then
  echo 'ANDROID_APP_LINK_HOST must be a single lowercase DNS hostname.' >&2
  exit 1
fi

flutter build appbundle --release --no-pub --dart-define="APP_ENV=$1" \
  --dart-define="ANDROID_APP_LINK_HOST=$ANDROID_APP_LINK_HOST"
jarsigner -verify -strict -keystore "$ANDROID_KEYSTORE" \
  -storepass:env ANDROID_STORE_PASSWORD \
  build/app/outputs/bundle/release/app-release.aab "$ANDROID_KEY_ALIAS"
python3 -E android/verify-candidate-manifest.py "$ANDROID_APP_LINK_HOST"
