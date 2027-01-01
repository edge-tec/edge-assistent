#!/usr/bin/env bash
# Daily Linux/macOS cron job. Keep the file lock for the CLI's entire lifetime.
set -euo pipefail
PROJECT_DIR="${PROJECT_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
cd "$PROJECT_DIR"
mkdir -p logs
"${VENV_PYTHON:-.venv/bin/python}" - >> "logs/pipeline_$(date +%F).log" 2>&1 <<'PY'
from datetime import datetime
from pathlib import Path
import fcntl
import os
import sys

with open("logs/pipeline.lock", "a") as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(datetime.now().isoformat(), "Daily pipeline already active")
        sys.exit(0)
    os.set_inheritable(lock.fileno(), True)
    print(datetime.now().isoformat(), "Starting scheduled pipeline", flush=True)
    os.execv(sys.executable, [sys.executable, "cli.py", "--topics-file", str(Path("topics.txt").resolve())])
PY
