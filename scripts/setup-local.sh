#!/usr/bin/env bash
source "$(dirname -- "${BASH_SOURCE[0]}")/local-common.sh"

installer=()
if [[ "$EUID" != 0 ]]; then installer=(sudo); fi
if ! command -v apt-get >/dev/null; then
  echo "Install Python 3.12 with venv, curl, Poppler and Tesseract with eng/fra/ara using your distribution." >&2
  exit 1
fi
"${installer[@]}" apt-get update
"${installer[@]}" apt-get install -y python3 python3-venv curl ca-certificates poppler-utils \
  tesseract-ocr tesseract-ocr-eng tesseract-ocr-fra tesseract-ocr-ara
interpreter="${COMPTAFLOW_PYTHON:-python3}"
"$interpreter" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))' ||
  { echo 'Set COMPTAFLOW_PYTHON to an installed Python 3.12 interpreter.' >&2; exit 1; }
[[ -x "$python" ]] || "$interpreter" -m venv .venv
"$python" -m pip install -r requirements.txt
"$python" -m pip check
install -d -m 700 "$data"
"$python" - "$database" "$key_file" <<'PY'
import base64
import os
from pathlib import Path
import sys
database, key_file = map(Path, sys.argv[1:])
provided = os.environ.get("COMPTAFLOW_STORAGE_KEY")
if not key_file.exists():
    if database.exists() and not provided:
        raise SystemExit("Set the existing COMPTAFLOW_STORAGE_KEY to adopt this database.")
    value = provided or base64.b64encode(os.urandom(32)).decode("ascii")
    if len(base64.b64decode(value, validate=True)) != 32:
        raise SystemExit("Expected a base64-encoded 32-byte storage key.")
    with key_file.open("x", encoding="ascii") as file:
        file.write(value + "\n")
PY
load_storage_key
"$python" -m app.web --db "$database" check
if ! command -v ollama >/dev/null; then
  echo "Install Ollama from https://docs.ollama.com/linux, then start it and rerun setup." >&2
  exit 1
fi
model="$("$python" -c 'from app.model_dispatch import load_config; print(load_config()["ollama"]["model"])')"
ollama list >/dev/null
ollama show "$model" >/dev/null 2>&1 || ollama pull "$model"
check_model
