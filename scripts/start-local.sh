#!/usr/bin/env bash
source "$(dirname -- "${BASH_SOURCE[0]}")/local-common.sh"

load_storage_key
exec 9>"$data/startup.lock"
flock -x 9
if owned_workspace >/dev/null; then
  echo "ComptaFlow is already running at http://127.0.0.1:8765"
  exit 0
fi
"$python" -m app.web --db "$database" check
check_model
nohup "$python" -m app.web --db "$database" serve 9>&- >>"$data/workspace.log" 2>&1 </dev/null &
pid=$!
tick="$(sed 's/^.*) //' "/proc/$pid/stat" | cut -d ' ' -f 20)"
printf '%s %s %s\n' "$pid" "$tick" "$(cat /proc/sys/kernel/random/boot_id)" > "$pid_file"
for attempt in {1..30}; do
  if ! kill -0 "$pid" 2>/dev/null; then break; fi
  if owned_workspace >/dev/null && curl --noproxy '*' --silent --fail --max-time 1 http://127.0.0.1:8765/health >/dev/null; then
    echo "ComptaFlow is running at http://127.0.0.1:8765"
    exit 0
  fi
  sleep 1
done
echo "Workspace failed its startup health check. See data/workspace.log." >&2
exit 1
