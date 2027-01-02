#!/usr/bin/env bash
# Run on the Linux host as the application account after hostvra_install.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
export OLLAMA_HOST=127.0.0.1:11434
MODEL="${1:-auto}"
if [ "$MODEL" = auto ]; then
    MODEL="$(.venv/bin/python - <<'PY'
from modules.cloud_runtime import memory_limit
ram = (memory_limit() or 0) / 1024**3
if ram < 4:
    raise SystemExit("Less than 4 GiB or unknown RAM. Use a remote provider or explicitly select a model.")
print("qwen2.5:7b" if ram >= 12 else "qwen2.5:3b" if ram >= 8 else "qwen2.5:1.5b")
PY
)"
fi
if ! command -v ollama >/dev/null; then
    echo "Install Ollama on this host first, or use the local-ai Compose profile."
    exit 1
fi
if ! ollama list >/dev/null 2>&1; then
    systemctl enable --now ollama
    for i in {1..30}; do
        if ollama list >/dev/null 2>&1; then break; fi
        sleep 1
    done
    ollama list >/dev/null
fi
ollama pull "$MODEL"
.venv/bin/python - "$MODEL" <<'PY'
import sys
from modules.integration_status import _probe
url = "http://127.0.0.1:11434/v1"
result = _probe("inhouse_ollama", (url,sys.argv[1]))
if result != "connected":
    sys.exit(f"Generation failed ({result}). No settings changed.")
print("Generation verified. Enable In-House AI in Settings using", url, sys.argv[1])
PY
