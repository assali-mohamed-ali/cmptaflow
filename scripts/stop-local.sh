#!/usr/bin/env bash
source "$(dirname -- "${BASH_SOURCE[0]}")/local-common.sh"

[[ -d "$data" ]] || exit 0
exec 9>"$data/startup.lock"
flock -x 9
pid="$(owned_workspace)" || { echo "No managed ComptaFlow workspace is running."; exit 0; }
kill -TERM "$pid"
for attempt in {1..10}; do
  if ! owned_workspace >/dev/null; then
    : > "$pid_file"
    echo "ComptaFlow stopped."
    exit 0
  fi
  sleep 1
done
echo "ComptaFlow still owns the process after SIGTERM." >&2
exit 1
