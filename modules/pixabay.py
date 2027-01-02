"""Shared, ordered Pixabay video-search keys. Only hashes identify credentials on disk."""
import hashlib
import json
import math
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from modules.media_connection import failure

URL = "https://pixabay.com/api/videos/"
CACHE_SECONDS = 86400


def keys(*parts):
    return tuple(dict.fromkeys(k for part in parts if part for k in re.split(r"[,;\s]+", part.strip()) if k))


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Unavailable(requests.RequestException):
    def __init__(self, state, seconds=0):
        self.state = state
        self.seconds = seconds
        super().__init__(state)


def _delay(headers, fallback):
    delays = []
    for name in ("retry-after", "x-ratelimit-reset"):
        value = headers.get(name)
        if not value:
            continue
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            try:
                seconds = parsedate_to_datetime(value).timestamp() - time.time()
            except (TypeError, ValueError, OverflowError):
                continue
        if math.isfinite(seconds) and seconds >= 0:
            delays.append(max(1, math.ceil(seconds)))
    return max(delays, default=fallback)


class Pixabay:
    def __init__(self, credentials, db_path=None):
        self.keys = keys(credentials) if isinstance(credentials,str) else keys(*credentials)
        db = Path(db_path or os.getenv("DB_PATH") or "database/video_brain.db")
        self.cached = False
        self.path = db.with_name(db.name+".pixabay.sqlite")

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path,timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript("""
              CREATE TABLE IF NOT EXISTS availability(
                id TEXT PRIMARY KEY, state TEXT, checked REAL, until REAL, remaining INTEGER);
              CREATE TABLE IF NOT EXISTS searches(
                id TEXT PRIMARY KEY, expires REAL, hits TEXT);
              CREATE TABLE IF NOT EXISTS claims(id TEXT PRIMARY KEY, expires REAL, owner TEXT);
            """)
            yield db

    def status(self):
        now = time.time()
        rows = []
        with self.db() as db:
            for index, key in enumerate(self.keys,1):
                row = db.execute("SELECT * FROM availability WHERE id=?",(_hash(key),)).fetchone()
                wait = max(0,math.ceil(row["until"]-now)) if row else 0
                state = row["state"] if row else "unverified"
                if row and row["until"] and not wait:
                    state = "ready_to_retry"
                rows.append(dict(slot=index,state=state,retry_seconds=wait,
                                 remaining=row["remaining"] if row and (wait or now-row["checked"]<60) else None,
                                 checked_at=row["checked"] if row else None))
        return rows

    def wait(self):
        return min((r["retry_seconds"] for r in self.status()),default=0)

    def rate_wait(self):
        rows = self.status()
        if rows and all(row["retry_seconds"] for row in rows) and any(row["state"]=="rate_limited" for row in rows):
            return min(row["retry_seconds"] for row in rows)
        return 0

    def search(self, query, per_page=12, timeout=12, *, refresh=False):
        self.cached = False
        if not self.keys:
            raise Unavailable("missing")
        params = {"q":" ".join(query.split())[:100],"per_page":per_page,"safesearch":"true"}
        ident = _hash(json.dumps([params,sorted(_hash(k) for k in self.keys)],sort_keys=True))
        owner = os.urandom(12).hex()
        # Serialize identical searches without blocking unrelated queries or the job database.
        deadline = time.monotonic()+min(timeout,10)
        while True:
            now = time.time()
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                cached = db.execute("SELECT hits FROM searches WHERE id=? AND expires>?",(ident,now)).fetchone()
                if cached and not refresh:
                    self.cached = True
                    return json.loads(cached[0])
                db.execute("DELETE FROM claims WHERE expires<=?",(now,))
                if db.execute("INSERT OR IGNORE INTO claims VALUES(?,?,?)",
                              (ident,now+(timeout+6)*len(self.keys)+10,owner)).rowcount:
                    break
            if time.monotonic()>=deadline:
                raise Unavailable("timeout",5)
            time.sleep(.1)
        try:
            hits = self._request(params,timeout)
            with self.db() as db:
                db.execute("DELETE FROM searches WHERE expires<=?",(time.time(),))
                db.execute("INSERT OR REPLACE INTO searches VALUES(?,?,?)",
                           (ident,time.time()+CACHE_SECONDS,json.dumps(hits)))
            return hits
        finally:
            with self.db() as db:
                db.execute("DELETE FROM claims WHERE id=? AND owner=?",(ident,owner))

    def _request(self,params,timeout):
        failures = []
        for key in self.keys:
            kid = _hash(key)
            with self.db() as db:
                row = db.execute("SELECT state,until FROM availability WHERE id=?",(kid,)).fetchone()
                if row and row["until"]>time.time():
                    failures.append(row["state"])
                    continue
            hits = None
            remaining = None
            try:
                for attempt in range(3):
                    try:
                        response = requests.get(URL,params={**params,"key":key},timeout=(4,timeout),allow_redirects=False)
                        break
                    except requests.ConnectionError as exc:
                        if failure(exc) != "dns_error" or attempt == 2:
                            raise
                        time.sleep(2**attempt)
                headers = {k.lower():str(v) for k,v in response.headers.items()}
                if headers.get("x-ratelimit-remaining","").isdigit():
                    remaining = int(headers["x-ratelimit-remaining"])
                code = response.status_code
                if code == 429:
                    state, delay = "rate_limited", _delay(headers,60)
                    remaining = 0
                elif code in (401,403) or (code==400 and "key" in response.text.lower()):
                    state, delay = "access_denied", 900
                elif code == 200:
                    data = response.json()
                    if not isinstance(data,dict) or not isinstance(data.get("hits"),list):
                        raise ValueError("Invalid response")
                    hits = data["hits"]
                    state, delay = ("rate_limited",_delay(headers,60)) if remaining==0 else ("connected",0)
                else:
                    state,delay = "invalid_response",30
            except requests.Timeout:
                state,delay = "timeout",15
            except requests.RequestException as exc:
                reason = failure(exc)
                if reason in ("dns_error","tls_error","proxy_error"):
                    # No credential reached the API. Preserve the pool's quota state.
                    raise Unavailable(reason,15) from None
                state,delay = "network_error",15
            except (TypeError,ValueError):
                state,delay = "invalid_response",30
            now = time.time()
            with self.db() as db:
                db.execute("""INSERT INTO availability VALUES(?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET state=excluded.state,checked=excluded.checked,
                    until=excluded.until,remaining=excluded.remaining
                    WHERE availability.until<=excluded.checked OR excluded.until>availability.until""",
                    (kid,state,now,now+delay if delay else 0,remaining))
            if hits is not None:
                return hits
            failures.append(state)
            if state not in ("rate_limited","access_denied"):
                break  # Connection outages affect the endpoint, not a specific credential.
        reason = "rate_limited" if "rate_limited" in failures else failures[-1]
        raise Unavailable(reason,self.wait())
