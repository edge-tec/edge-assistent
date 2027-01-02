#!/usr/bin/env bash
# Optional Ubuntu setup. Run from an installed Edge project as the service user.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -s)" == Linux && ( "$(id -u)" != 0 || ( "${1:-}" == --container && -e /.dockerenv ) ) ]] || { echo "Use the Linux app account, not root."; exit 1; }
command -v ffmpeg >/dev/null
if [[ "${1:-}" != --container ]]; then
  test -x .venv/bin/python
  test -f .env
fi
umask 077
root="$PWD/.voice-local"
mkdir -p "$root"
python3 -m venv "$root/venv"
py="$root/venv/bin/python"
"$py" -m pip install --index-url https://download.pytorch.org/whl/cpu 'torch>=2.6,<3'
"$py" -m pip install 'transformers>=4.48,<5' safetensors numpy
"$py" - "$root" <<'PY'
from huggingface_hub import snapshot_download, hf_hub_download
from pathlib import Path
import sys, hashlib
root = Path(sys.argv[1])
snapshot_download("openai/whisper-small",local_dir=root/"small",
                  allow_patterns=["*.json","merges.txt","model.safetensors"])
speaker = hf_hub_download("ResembleAI/chatterbox","ve.safetensors",
                         revision="5bb1f6ee58e50c3b8d408bc82a6d3740c2db6e18",local_dir=root)
if hashlib.sha256(Path(speaker).read_bytes()).hexdigest() != "f0921cab452fa278bc25cd23ffd59d36f816d7dc5181dd1bef9751a7fb61f63c":
    raise SystemExit("Speaker model mismatch")
PY
head -c 64000 /dev/zero | HF_HUB_OFFLINE=1 OMP_NUM_THREADS=2 "$py" -I scripts/local_speech.py "$root/small" >/dev/null
if [[ "${1:-}" == --container ]]; then
  echo "Voice models ready in the persistent runtime volume. Restart the app when idle."
  exit 0
fi
.venv/bin/python - "$root" <<'PY'
from pathlib import Path
from dotenv import set_key
import sys
for key, name in [("EDGE_STT_PYTHON","venv/bin/python"),("EDGE_STT_MODEL","small"),("EDGE_SPEAKER_MODEL","ve.safetensors")]:
    set_key(".env",key,str(Path(sys.argv[1])/name))
PY
echo "Local model smoke test passed. Reload Edge API and dashboard to apply settings."
