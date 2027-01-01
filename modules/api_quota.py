"""Local rolling request caps shared by processes using one app database."""
from contextlib import closing
import math
from pathlib import Path
import sqlite3
import time


class BudgetExceeded(RuntimeError):
    def __init__(self,seconds):
        self.seconds=seconds
        super().__init__(f"Local Gemini request limit reached. Retry in {seconds}s.")


class BudgetUnavailable(RuntimeError):
    pass


def configure(path,minute,day):
    if any(type(n) is not int or not 0<=n<=10000000 for n in (minute,day)):
        raise ValueError("Use whole numbers from 0 to 10000000.")
    with closing(sqlite3.connect(path)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS ai_budget(id INTEGER PRIMARY KEY,minute INTEGER,day INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS ai_requests(at REAL NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS ai_requests_at ON ai_requests(at)")
        db.execute("INSERT OR REPLACE INTO ai_budget VALUES(1,?,?)",(minute,day))


def status(path,*,reserve=False):
    result={"minute_limit":0,"day_limit":0,"minute_used":0,"day_used":0,"retry_seconds":0}
    if not Path(path).is_file():
        return result
    try:
        with closing(sqlite3.connect(path,timeout=2)) as db,db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_budget' AND type='table'").fetchone():
                return result
            db.execute("BEGIN IMMEDIATE" if reserve else "BEGIN")
            now=time.time()
            caps=db.execute("SELECT minute,day FROM ai_budget WHERE id=1").fetchone()
            if not caps or any(type(n) is not int or not 0<=n<=10000000 for n in caps):
                raise BudgetUnavailable("Request limits unavailable")
            if reserve:
                db.execute("DELETE FROM ai_requests WHERE at<=?",(now-86400,))
            for name,window,limit in zip(("minute","day"),(60,86400),caps):
                count=db.execute("SELECT count(*) FROM ai_requests WHERE at>?",(now-window,)).fetchone()[0]
                result[name+"_used"]=count
                result[name+"_limit"]=limit
                if limit and count>=limit:
                    stamp=db.execute("SELECT at FROM ai_requests WHERE at>? ORDER BY at LIMIT 1 OFFSET ?",
                                     (now-window,count-limit)).fetchone()[0]
                    result["retry_seconds"]=max(result["retry_seconds"],math.ceil(stamp+window-now))
            if reserve and not result["retry_seconds"] and any(caps):
                db.execute("INSERT INTO ai_requests VALUES(?)",(now,))
    except sqlite3.Error:
        raise BudgetUnavailable("Cannot verify local request limits") from None
    if reserve and result["retry_seconds"]:
        raise BudgetExceeded(result["retry_seconds"])
    return result


def route_event(path,event,detail,service="gemini"):
    """Record routing decisions without credentials, prompts or provider errors."""
    try:
        with closing(sqlite3.connect(path,timeout=.4)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS api_retry_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,service TEXT NOT NULL,
                event_type TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))""")
            db.execute("INSERT INTO api_retry_events(service,event_type,detail) VALUES(?,?,?)",
                       (service,event,detail))
    except sqlite3.Error:
        pass
