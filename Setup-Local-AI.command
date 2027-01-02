#!/bin/bash
# macOS: enable local fallback only after the local model generates a reply.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
export OLLAMA_HOST=127.0.0.1:11434
model=qwen2.5:7b
test -x .venv/bin/python || { echo "Project virtual environment missing"; exit 1; }
if ! command -v ollama >/dev/null; then
    brew install ollama
fi
if ! ollama list >/dev/null 2>&1; then
    brew services start ollama
    for i in {1..30}; do
        if ollama list >/dev/null 2>&1; then break; fi
        sleep 1
    done
    ollama list >/dev/null
fi
if ! ollama show "$model" >/dev/null 2>&1; then
    ollama pull "$model"
fi
.venv/bin/python - "$model" <<'PY'
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from dotenv import set_key, dotenv_values
from modules.integration_status import _probe

model = sys.argv[1]
url = "http://127.0.0.1:11434/v1"
state = _probe("inhouse_ollama", (url, model))
if state != "connected":
    sys.exit(f"Local inference failed ({state}). Settings unchanged.")
env = Path(".env")
original = env.read_bytes()
updates = {"INHOUSE_LLM_URL":url, "INHOUSE_LLM_MODEL":model, "INHOUSE_LLM_ENABLED":"true"}
with NamedTemporaryFile(dir=env.parent,delete=False) as handle:
    temp = Path(handle.name)
    handle.write(original)
try:
    for key, value in updates.items():
        set_key(str(temp), key, value, quote_mode="never")
    if not updates.items() <= dotenv_values(temp).items() or original != env.read_bytes():
        sys.exit("Configuration changed. Retry setup.")
    temp.chmod(0o600)
    os.replace(temp, env)
finally:
    temp.unlink(missing_ok=True)
print("Local generation verified. Ollama fallback enabled. Run Restart.command to reload workers.")
PY
