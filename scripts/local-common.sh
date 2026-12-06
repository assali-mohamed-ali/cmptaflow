#!/usr/bin/env bash
set -euo pipefail

[[ "$(uname -s)" == Linux ]] || { echo "Use the README Windows commands on this host." >&2; exit 1; }
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
umask 077
data="$PWD/data"
database="$data/demo.sqlite3"
python="$PWD/.venv/bin/python"
key_file="$data/storage.key"
pid_file="$data/workspace.pid"

load_storage_key() {
  [[ -f "$key_file" && ! -L "$key_file" && -O "$key_file" && "$(stat -c '%a' -- "$key_file")" == 600 ]] ||
    { echo "Run scripts/setup-local.sh with the database's existing storage key if applicable." >&2; return 1; }
  read -r COMPTAFLOW_STORAGE_KEY < "$key_file"
  export COMPTAFLOW_STORAGE_KEY
}

check_model() {
  "$python" - <<'PY'
from scripts.probe_demo import OLLAMA, request_json
from app.model_dispatch import load_config
settings = load_config()["ollama"]
models = request_json(f"{OLLAMA}/api/tags", 5)["models"]
if not any((item["name"], item["digest"]) == (settings["model"], settings["digest"]) for item in models):
    raise SystemExit("Ollama does not have the model digest pinned in config/demo.toml.")
print("Ollama model digest verified.")
PY
}

owned_workspace() {
  local pid tick boot current
  [[ -f "$pid_file" && ! -L "$pid_file" ]] || return 1
  read -r pid tick boot < "$pid_file" || return 1
  [[ "$pid" =~ ^[1-9][0-9]*$ && "$tick" =~ ^[0-9]+$ && "$boot" == "$(cat /proc/sys/kernel/random/boot_id)" ]] || return 1
  [[ -r "/proc/$pid/stat" && -r "/proc/$pid/cmdline" && -O "/proc/$pid" ]] || return 1
  current="$(sed 's/^.*) //' "/proc/$pid/stat" | cut -d ' ' -f 20)"
  [[ "$current" == "$tick" && "$(tr '\000' '\n' < "/proc/$pid/cmdline")" == "$(printf '%s\n' "$python" -m app.web --db "$database" serve)" ]] || return 1
  printf '%s\n' "$pid"
}
