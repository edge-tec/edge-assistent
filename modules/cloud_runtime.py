"""Single-host deployment checks. Health probes never call a paid provider."""
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import time
from urllib.request import build_opener, ProxyHandler


def memory_limit(root=Path("/sys/fs/cgroup")):
    limits = []
    for filename in ("memory.max", "memory/memory.limit_in_bytes"):
        try:
            value = int((root / filename).read_text())
            if 0 < value < 2**60:
                limits.append(value)
        except (OSError, ValueError):
            pass
    try:
        limits.append(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, ValueError, OSError):
        pass
    return min(limits) if limits else None


def memory_pressure(root=Path("/sys/fs/cgroup")):
    for maximum, current in (("memory.max","memory.current"),
                             ("memory/memory.limit_in_bytes","memory/memory.usage_in_bytes")):
        try:
            limit = int((root/maximum).read_text())
            if 0 < limit < 2**60:
                return round(int((root/current).read_text()) * 100 / limit, 1)
        except (ValueError, OSError):
            pass
    return 0.0


def worker_slots():
    limit = memory_limit()
    small = bool(limit and limit < 8 * 1024**3)
    n = 1 if small else 2
    requested = os.getenv("EDGE_RENDER_WORKERS","1")
    render = int(requested) if requested in ("1","2","3","4") and not small else 1
    return {"research":n,"ai_generation":n,"rendering":render,"publishing":1,"general":n}


def worker_health(path, now=None):
    stamp = time.time() if now is None else now
    result = {"database":False, "worker":False, "scheduler":False}
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
            values = dict(db.execute("SELECT key,value FROM ops_state WHERE key IN ('heartbeat','scheduler_heartbeat')"))
            result["database"] = True
            for key,label,ttl in (("heartbeat","worker",35),("scheduler_heartbeat","scheduler",90)):
                result[label] = 0 <= stamp-float(values.get(key,0)) < ttl
    except (sqlite3.Error, ValueError, TypeError, OSError):
        pass
    return result


def probe_interval():
    try:
        minutes = int(os.getenv("EDGE_PROBE_INTERVAL_MINUTES","0"))
    except ValueError:
        return 0
    return min(1440,max(15,minutes)) if minutes > 0 else 0


def check_integrations(cfg, now=None):
    """Persist the next eligible time before sending requests, including on reboot."""
    interval = probe_interval()
    if not interval:
        return False
    from modules.integration_status import integration_status
    stamp = time.time() if now is None else now
    with closing(sqlite3.connect(cfg.db_path,timeout=3)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT value FROM ops_state WHERE key='last_auto_probe'").fetchone()
        if row and 0 <= stamp-float(row[0]) < interval*60:
            return False
        if db.execute("SELECT emergency_stop FROM emergency_control WHERE id=1").fetchone()[0]:
            return False
        db.execute("INSERT OR REPLACE INTO ops_state VALUES('last_auto_probe',?)",(str(stamp),))
    integration_status(cfg, live=True)
    return True


def probe(name):
    if name == "worker":
        from config.settings import Settings
        return all(worker_health(Settings().db_path).values())
    api = name == "api"
    port = os.getenv("API_PORT","8008") if api else os.getenv("DASHBOARD_PORT",os.getenv("PORT","8501"))
    path = "/health" if api else "/_stcore/health"
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{int(port)}{path}",timeout=3) as response:
            body = response.read(4096)
            return response.status == 200 and (b"edge-growth-unified-api" in body if api else body.strip()==b"ok")
    except (OSError,ValueError):
        return False


def check_all():
    mode = os.getenv("APP_MODE","all").strip().lower()
    services = ["api","dashboard","worker"] if mode=="all" else [mode]
    checks = {name:probe(name) for name in services if name in ("api","dashboard","worker")}
    print(" ".join(f"{name}={'ok' if ok else 'down'}" for name,ok in checks.items()))
    return bool(checks) and all(checks.values())


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    raise SystemExit(0 if check_all() else 1)
