"""One-shot requests for an interactive, outbound-only desktop companion."""
import time
import uuid

ACTIONS = ("Open app","Close app","Browser check","Website status","Find files",
           "Organize copies","Extract document","Analyze screenshot","Draft email",
           "Calendar event","GitHub latest","Local health","Backup","Check updates","Resources")


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS desktop_jobs(
        id TEXT PRIMARY KEY, device TEXT, action TEXT, created REAL, status TEXT, result TEXT)""")


def stopped(db):
    return bool(db.execute("SELECT emergency_stop FROM emergency_control WHERE id=1").fetchone()[0])


def enqueue(engine,device,action):
    import re
    if action not in ACTIONS or not re.fullmatch("[a-zA-Z0-9_-]{1,40}",device):
        raise ValueError("Use a device name with 1–40 letters, digits, _ or -.")
    with engine.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        setup(db)
        if stopped(db):
            raise ValueError("Emergency Stop")
        db.execute("INSERT INTO desktop_jobs VALUES(?,?,?,?,'pending','')",
                   (uuid.uuid4().hex,device,action,time.time()))


def exchange(engine,device,job="",status="",result=""):
    with engine.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        setup(db)
        db.execute("UPDATE desktop_jobs SET status='expired' WHERE status IN ('pending','offered') AND created<?",
                   (time.time()-600,))
        if status in ("done","failed","declined"):
            db.execute("UPDATE desktop_jobs SET status=?,result=? WHERE device=? AND id=? AND status='running'",
                       (status,result[:240],device,job))
            return {}
        if stopped(db):
            return {"stop":True}
        if job:
            ok = db.execute("UPDATE desktop_jobs SET status='running' WHERE device=? AND id=? AND status='offered'",
                            (device,job))
            return {"ok":bool(ok.rowcount)}
        row = db.execute("SELECT id,action FROM desktop_jobs WHERE device=? AND status='pending' ORDER BY created LIMIT 1",(device,)).fetchone()
        if not row:
            return {}
        db.execute("UPDATE desktop_jobs SET status='offered' WHERE id=?",(row["id"],))
        return dict(row)
