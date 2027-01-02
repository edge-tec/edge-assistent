#!/bin/zsh
# macOS: restart only this project's launcher, never unrelated port owners.
set -eu
cd "${0:A:h}"
exec .venv/bin/python - <<'PY'
import os, sqlite3, subprocess, sys, time
from pathlib import Path
from urllib.request import urlopen

root = Path.cwd()
def owners(*args):
    result = subprocess.run(["lsof", "-nP", "-FpR", *args], capture_output=True, text=True)
    if result.returncode not in (0,1):
        sys.exit("Cannot check running processes.")
    return [int(line[1:]) for line in result.stdout.splitlines() if line.startswith("R")]

def services():
    return [owners("-iTCP:"+str(port),"-sTCP:LISTEN") for port in (8008,8501)]

def check_idle():
    with sqlite3.connect("file:database/video_brain.db?mode=ro",uri=True) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='autonomous_tasks'").fetchone() and db.execute(
                "SELECT 1 FROM autonomous_tasks WHERE worker_id!='' AND lease_expires_at>? LIMIT 1",(time.time(),)).fetchone():
            sys.exit("A Task Hub worker is busy. Wait for the active task before restarting.")
        if db.execute("SELECT 1 FROM ops_jobs WHERE status IN ('running','publishing') LIMIT 1").fetchone():
            sys.exit("A job is running. Retry when System & Jobs is idle.")

if not (root/"database/video_brain.db").is_file():
    sys.exit("Project database not found.")
running = services()
if any(running):
    if not all(len(p)==1 for p in running) or len({p[0] for p in running})!=1:
        sys.exit("Unexpected service layout. No processes stopped.")
    parent = running[0][0]
    cwd = subprocess.check_output(["lsof","-a","-p",str(parent),"-d","cwd","-Fn"],text=True)
    try:
        command = subprocess.check_output(["ps","-p",str(parent),"-o","command="],text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        sys.exit("Cannot verify launcher identity here. Open Restart.command in Finder. No processes stopped.")
    if "n"+str(root) not in cwd.splitlines() or not command.removesuffix(" --local-desktop").endswith((" start_hostvra.py","/start_hostvra.py")):
        sys.exit("Launcher identity not confirmed. No processes stopped.")
    check_idle()
    if services()!=running:
        sys.exit("Services changed. Retry.")
    print("Stopping Auto Pilot...",flush=True)
    os.kill(parent,15)
    for _ in range(30):
        time.sleep(.5)
        if not any(services()):
            break
    else:
        sys.exit("Services still stopping. Wait and retry.")
# Retire an old standalone worker only after checking its lock, command and working directory.
from start_hostvra import existing_worker
from config.settings import Settings
if existing_worker():
    check_idle()
    lock = str(Settings().db_path.resolve())+".worker.lock"
    holders = subprocess.check_output(["lsof","-t",lock],text=True).split()
    if len(holders)!=1:
        sys.exit("Cannot identify a single standalone worker.")
    pid = holders[0]
    cwd = subprocess.check_output(["lsof","-a","-p",pid,"-d","cwd","-Fn"],text=True)
    command = subprocess.check_output(["ps","-p",pid,"-o","command="],text=True).strip()
    if "n"+str(root) not in cwd.splitlines() or not command.endswith((" worker.py","/worker.py")):
        sys.exit("Unrecognized worker. No standalone process stopped.")
    with sqlite3.connect(str(Settings().db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM ops_jobs WHERE status IN ('running','publishing')").fetchone() or db.execute(
                "SELECT 1 FROM studio_slots WHERE state='UPLOADING'").fetchone():
            sys.exit("Worker is busy. Retry after the current task.")
        if subprocess.check_output(["lsof","-t",lock],text=True).split()!=holders:
            sys.exit("Worker changed. Retry.")
        os.kill(int(pid),15)
    for _ in range(40):
        if not existing_worker():
            break
        time.sleep(.25)
    else:
        sys.exit("Standalone worker did not stop.")
print("Starting dashboard, API and worker...",flush=True)
app = subprocess.Popen([sys.executable,"start_hostvra.py","--local-desktop"])
try:
    for _ in range(45):
        if app.poll() is not None:
            sys.exit("Launcher exited. Check the errors above.")
        try:
            for url in ("http://127.0.0.1:8008/health","http://127.0.0.1:8501/_stcore/health"):
                with urlopen(url,timeout=2) as response:
                    if response.status!=200:
                        raise OSError()
            import json
            from urllib.error import HTTPError
            from urllib.request import Request
            with urlopen("http://127.0.0.1:8008/voice/health",timeout=2) as response:
                if json.load(response).get("speaker_guard") != 1:
                    raise OSError("Voice update not loaded")
            endpoint = "http://127.0.0.1:8008/voice/approvals"
            with urlopen(endpoint,timeout=2) as response:
                if response.status != 200:
                    raise OSError("Desktop login unavailable")
            try:
                with urlopen(Request(endpoint, headers={"X-Forwarded-For":"192.0.2.1"}),timeout=2):
                    raise SystemExit("Forwarded requests must require login.")
            except HTTPError as exc:
                if exc.code != 401:
                    raise
            from start_hostvra import existing_worker
            from config.settings import Settings
            from modules.operations import Ops
            if existing_worker() and Ops(Settings()).health()["worker"] and all(app.pid in p for p in services()):
                print("Ready: http://127.0.0.1:8501 — keep this window open.",flush=True)
                break
        except OSError:
            pass
        time.sleep(1)
    else:
        print("Startup not confirmed. Check logs before using the app.",flush=True)
    app.wait()
except KeyboardInterrupt:
    if app.poll() is None:
        app.terminate()
        app.wait()
PY
