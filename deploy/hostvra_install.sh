#!/usr/bin/env bash
# Edge Assistant Pro — 1-Command Hostvra Panel / Ubuntu VPS Installer
set -euo pipefail
umask 077

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_DIR"

echo "=== [1/5] Checking Python 3.11+ & FFmpeg ==="
if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update -y && sudo apt-get install -y poppler-utils ffmpeg python3-venv python3-pip fonts-noto-core tzdata
  fi
fi

PYTHON_BIN="$(command -v python3.12 || command -v python3.11 || command -v python3)"
echo "Using Python: $PYTHON_BIN"

echo "=== [2/5] Creating Virtual Environment (.venv) ==="
"$PYTHON_BIN" -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt

echo "=== [3/5] Preparing Folders & .env ==="
mkdir -p logs database output assets voices credentials drafts videos storage autopilot_data
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example"
fi

chmod 600 .env
chmod 700 credentials database
if ! grep -q "^APP_HOST=" .env; then
  echo "APP_HOST=127.0.0.1" >> .env
fi

echo "=== [4/5] Verifying Core Imports ==="
.venv/bin/python -c "import fastapi, streamlit, google.genai, PIL; print('ALL_CORE_DEPS_OK')"

echo "=== [5/5] Ready to Launch on Hostvra! ==="
echo "Start Command (Hostvra Python App Startup File): start_hostvra.py"
echo "Manual Run:  $APP_DIR/.venv/bin/python $APP_DIR/start_hostvra.py"
echo "Dashboard:   https://YOUR_DOMAIN/"
echo "Live Voice:  https://YOUR_DOMAIN/live"
echo "Nginx Proxy: Paste deploy/hostvra_nginx.conf into Hostvra Domain -> Nginx Custom Config"
