#!/usr/bin/env bash
source "$(dirname -- "${BASH_SOURCE[0]}")/local-common.sh"

load_storage_key
"$python" -m pip check
"$python" -m app.web --db "$database" check
languages="$(tesseract --list-langs)"
for language in eng fra ara; do
  grep -qx "$language" <<< "$languages" ||
    { echo "Missing Tesseract data for $language." >&2; exit 1; }
done
check_model
curl --noproxy '*' --silent --fail --max-time 5 http://127.0.0.1:8765/health/readiness
printf '\n'
