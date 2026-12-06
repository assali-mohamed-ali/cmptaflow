#!/usr/bin/env bash
# Test Linux process ownership and storage lifecycle with a simulated model readiness endpoint.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
root="$PWD"
scratch="$(mktemp -d)"
fixture_pid=""
cleanup() {
  if [[ -f "$scratch/scripts/stop-local.sh" ]]; then
    bash "$scratch/scripts/stop-local.sh" >/dev/null || true
  fi
  if [[ -n "$fixture_pid" ]]; then
    kill -TERM "$fixture_pid" 2>/dev/null || true
    wait "$fixture_pid" 2>/dev/null || true
  fi
}
trap cleanup EXIT

cp -R scripts "$scratch/scripts"
ln -s "$root/app" "$scratch/app"
ln -s "$root/config" "$scratch/config"
ln -s "$root/.venv" "$scratch/.venv"
mkdir "$scratch/data"
cd "$scratch"
.venv/bin/python - <<'PY'
import base64
import os
from pathlib import Path

Path("data/storage.key").write_text(base64.b64encode(os.urandom(32)).decode() + "\n")
PY

.venv/bin/python - <<'PY' &
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from app.model_dispatch import load_config


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/api/tags":
            self.send_error(404)
            return
        ollama = load_config()["ollama"]
        payload = json.dumps({"models": [{"name": ollama["model"], "digest": ollama["digest"]}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


HTTPServer(("127.0.0.1", 11434), Fixture).serve_forever()
PY
fixture_pid=$!
for attempt in {1..20}; do
  if curl --noproxy '*' --silent --fail --max-time 1 http://127.0.0.1:11434/api/tags >/dev/null; then break; fi
  sleep 0.5
done
bash scripts/start-local.sh
saved_pid="$(cut -d ' ' -f 1 data/workspace.pid)"
bash scripts/start-local.sh
[[ "$(cut -d ' ' -f 1 data/workspace.pid)" == "$saved_pid" ]]
bash scripts/check-local.sh
bash scripts/stop-local.sh
kill -0 "$fixture_pid"
if curl --noproxy '*' --silent --fail --max-time 2 http://127.0.0.1:8765/health >/dev/null; then
  echo "Workspace still accepts HTTP after stop." >&2
  exit 1
fi
echo "Linux lifecycle passed with a loopback readiness fixture."
