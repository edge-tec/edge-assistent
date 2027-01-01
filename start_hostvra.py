"""Universal Hostvra Panel Python App Launcher (supports dashboard, unified API, or both)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent


def _ensure_dirs() -> None:
    for folder in ("logs", "database", "output", "assets", "voices", "credentials", "drafts"):
        (ROOT / folder).mkdir(parents=True, exist_ok=True)


def main() -> int:
    load_dotenv(ROOT / ".env")
    if os.getenv("LOCAL_SKIP_AUTH","").strip().lower() in ("1","true","yes"):
        print("Hostvra requires LOCAL_SKIP_AUTH=false")
        return 1
    os.umask(0o077)
    _ensure_dirs()

    mode = os.getenv("APP_MODE", "all").strip().lower()
    dash_port = os.getenv("DASHBOARD_PORT", os.getenv("PORT", "8501"))
    api_port = os.getenv("API_PORT", "8008")
    host = os.getenv("APP_HOST", "127.0.0.1")
    py = sys.executable

    procs: list[subprocess.Popen] = []

    def _shutdown(signum, frame) -> None:  # noqa: ARG001
        for p in procs:
            if p.poll() is None:
                p.terminate()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    if mode in ("api", "all"):
        api_cmd = [
            py,
            "-m",
            "uvicorn",
            "api.server:app",
            "--host",
            host,
            "--port",
            str(api_port),
        ]
        procs.append(subprocess.Popen(api_cmd, cwd=str(ROOT)))

    if mode in ("dashboard", "all"):
        dash_cmd = [
            py,
            "-m",
            "streamlit",
            "run",
            str(ROOT / "ui" / "dashboard.py"),
            "--server.address",
            host,
            "--server.port",
            str(dash_port),
            "--server.headless",
            "true",
        ]
        procs.append(subprocess.Popen(dash_cmd, cwd=str(ROOT)))

    if not procs:
        print(f"Invalid APP_MODE='{mode}'. Use 'all', 'dashboard', or 'api'.")
        return 1

    procs.append(subprocess.Popen([py, "worker.py"], cwd=str(ROOT)))

    # Let the process manager restart the pair if either service stops.
    try:
        while True:
            for child in procs:
                code = child.poll()
                if code is not None:
                    return code or 1
            time.sleep(0.5)
    finally:
        for child in procs:
            if child.poll() is None:
                child.terminate()
        for child in procs:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    sys.exit(main())
