#!/bin/zsh
# macOS: restart only this project's launcher, never unrelated port owners.
set -eu
cd "${0:A:h}"
if [[ -t 0 ]] && ! .venv/bin/python -c 'from modules.access import configured; raise SystemExit(0 if configured() else 1)'; then
  echo "First sign-in: set a private admin password. Typing will be hidden."
  .venv/bin/python -m modules.access setup
fi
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
    return [owners("-iTCP:"+str(port),"-sTCP:LISTEN") for port in (8008,8501)] + [owners("database/video_brain.db.worker.lock")]

def check_idle():
    with sqlite3.connect("file:database/video_brain.db?mode=ro",uri=True) as db:
        if db.execute("SELECT 1 FROM ops_jobs WHERE status IN ('queued','running','publishing','retry') LIMIT 1").fetchone():
            sys.exit("Jobs are active or queued. Retry when System & Jobs is idle.")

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
    if "n"+str(root) not in cwd.splitlines() or not command.endswith((" start_hostvra.py","/start_hostvra.py")):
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
print("Starting dashboard, API and worker...",flush=True)
app = subprocess.Popen([sys.executable,"start_hostvra.py"])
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
            with urlopen("http://127.0.0.1:8008/voice/health",timeout=2) as response:
                if json.load(response).get("speaker_guard") != 1:
                    raise OSError("Voice update not loaded")
            try:
                with urlopen("http://127.0.0.1:8008/integrations/status",timeout=2):
                    raise SystemExit("Admin sign-in is not enforced. Check LOCAL_SKIP_AUTH.")
            except HTTPError as exc:
                if exc.code != 401:
                    raise
            if all(app.pid in p for p in services()):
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
