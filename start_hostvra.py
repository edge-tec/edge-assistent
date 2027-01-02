"""Universal Hostvra Panel Python App Launcher (supports dashboard, unified API, or both)."""

from __future__ import annotations

import os
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path
from dotenv import load_dotenv, set_key

ROOT = Path(__file__).resolve().parent


def _ensure_dirs() -> None:
    for folder in ("logs", "database", "output", "assets", "voices", "credentials", "drafts"):
        (ROOT / folder).mkdir(parents=True, exist_ok=True)


def ensure_meta_verify_token(env_path: Path) -> None:
    """Provision a persistent, independent verification token before starting children."""
    if os.getenv("META_WEBHOOK_VERIFY_TOKEN", "").strip() not in ("", "change_me_verify_token"):
        return
    token = secrets.token_urlsafe(32)
    saved, _, _ = set_key(str(env_path), "META_WEBHOOK_VERIFY_TOKEN", token, quote_mode="never")
    if not saved:
        raise RuntimeError("Could not save Meta webhook verification token")
    os.environ["META_WEBHOOK_VERIFY_TOKEN"] = token


def existing_worker():
    """An independently launched Mac worker may already own this project's lock."""
    if os.name != "posix":
        return False
    import fcntl
    from config.settings import Settings
    path = Path(str(Settings().db_path)+".worker.lock")
    if not path.exists():
        return False
    with path.open("a+b") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def main() -> int:
    load_dotenv(ROOT / ".env")
    desktop = sys.argv[1:] == ["--local-desktop"]
    os.environ.pop("EDGE_DESKTOP_PROCESS",None)
    if desktop:
        os.environ.update(EDGE_DESKTOP_PROCESS="1", APP_HOST="127.0.0.1",
                          API_PORT="8008", DASHBOARD_PORT="8501", APP_MODE="all")
    if os.getenv("LOCAL_SKIP_AUTH","").strip().lower() in ("1","true","yes"):
        print("Hostvra requires LOCAL_SKIP_AUTH=false")
        return 1
    os.umask(0o077)
    _ensure_dirs()
    ensure_meta_verify_token(ROOT / ".env")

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
        if desktop:
            api_cmd.append("--no-proxy-headers")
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

    independent = desktop and existing_worker()
    if not independent:
        procs.append(subprocess.Popen([py, "worker.py"], cwd=str(ROOT)))

    # Let the process manager restart the pair if either service stops.
    try:
        while True:
            if independent and not existing_worker():
                procs.append(subprocess.Popen([py, "worker.py"], cwd=str(ROOT)))
                independent = False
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
