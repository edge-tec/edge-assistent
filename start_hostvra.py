"""Universal Hostvra Panel Python App Launcher (supports dashboard, unified API, or both)."""

from __future__ import annotations

import os
from modules.cloud_runtime import probe
import secrets
import errno
import tempfile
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
    try:
        saved, _, _ = set_key(str(env_path), "META_WEBHOOK_VERIFY_TOKEN", token, quote_mode="never")
    except OSError as exc:
        if exc.errno != errno.EBUSY or not env_path.is_file():
            raise
        # A single-file container bind mount cannot be atomically renamed.
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp)/".env"
            copy.write_bytes(env_path.read_bytes())
            saved, _, _ = set_key(str(copy), "META_WEBHOOK_VERIFY_TOKEN", token, quote_mode="never")
            if saved:
                env_path.write_bytes(copy.read_bytes())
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


def stop_child(child):
    if child.poll() is None:
        child.terminate()
    try:
        child.wait(timeout=12)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def supervise(commands, desktop=False):
    """Restart only the failed component. Throttle crash loops independently."""
    children = {}
    started, failures, misses, due, next_probe = {}, {}, {}, {}, {}
    stopping = False

    def shutdown(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        while not stopping:
            now = time.monotonic()
            for name, cmd in commands.items():
                if stopping or now < due.get(name,0):
                    continue
                if name not in children:
                    if desktop and name=="worker" and existing_worker():
                        due[name] = now+5
                        continue
                    children[name] = subprocess.Popen(cmd,cwd=str(ROOT))
                    started[name], next_probe[name], misses[name] = now, now+90, 0
                    continue
                child = children[name]
                if child.poll() is None:
                    if desktop or now < next_probe[name]:
                        continue
                    next_probe[name] = now+20
                    misses[name] = 0 if probe(name) else misses[name]+1
                    if misses[name] < 3:
                        continue
                    stop_child(child)
                del children[name]
                if desktop:
                    return child.returncode or 1
                failures[name] = 1 if now-started[name] >= 300 else failures.get(name,0)+1
                delay = min(60, 2**min(6,failures[name]))
                print(f"{name} stopped or unhealthy. Restart in {delay}s",flush=True)
                due[name] = now+delay
            time.sleep(0.5)
    finally:
        for child in children.values():
            if child.poll() is None:
                child.terminate()
        for child in children.values():
            stop_child(child)
    return 0


def main() -> int:
    os.chdir(ROOT)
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
    if not desktop:
        os.environ["EDGE_CLOUD_RUNTIME"]="1"
        os.environ.setdefault("TZ","Asia/Dhaka")
        if hasattr(time,"tzset"):
            time.tzset()
    ensure_meta_verify_token(ROOT / ".env")

    mode = os.getenv("APP_MODE", "all").strip().lower()
    dash_port = os.getenv("DASHBOARD_PORT", os.getenv("PORT", "8501"))
    api_port = os.getenv("API_PORT", "8008")
    host = os.getenv("APP_HOST", "127.0.0.1")
    py = sys.executable

    commands = {}
    if mode not in ("api","dashboard","worker","all"):
        print("APP_MODE must be api, dashboard, worker or all")
        return 1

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
        commands["api"] = api_cmd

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
        commands["dashboard"] = dash_cmd

    if mode in ("worker","all"):
        commands["worker"] = [py,"worker.py"]
    return supervise(commands, desktop)


if __name__ == "__main__":
    sys.exit(main())
