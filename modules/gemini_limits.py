"""Share Gemini cooldowns between the API, dashboard and worker via their local database."""
import hashlib
from modules import api_quota
from contextlib import closing
import math
import re
import sqlite3
import threading
from config.settings import Settings
import time
from email.utils import parsedate_to_datetime

_lock = threading.Lock()
_limits = {}


class RateLimited(RuntimeError):
    def __init__(self, seconds):
        self.seconds = seconds
        super().__init__(f"Gemini 429: retry in {seconds}s")


def _key(api_key, model):
    return hashlib.sha256(api_key.strip().encode()).digest(), model.removeprefix("models/")


def _load(key,path=None):
    local = _limits.get(key, (0, 0))
    path = path or Settings().db_path
    if path.is_file():
        try:
            with closing(sqlite3.connect(path, timeout=0.2)) as db:
                row = db.execute("SELECT until, backoff FROM gemini_cooldown WHERE identity=? AND model=?", key).fetchone()
                if row and row[0] > local[0]:
                    return row
        except sqlite3.Error:
            # Fresh installations have no table until the first rate limit.
            pass
    return local


def _store(key, until, backoff,path=None):
    _limits[key] = (until, backoff)
    path = path or Settings().db_path
    if not path.is_file():
        return
    try:
        with closing(sqlite3.connect(path, timeout=0.5)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS gemini_cooldown
                (identity BLOB, model TEXT, until REAL, backoff INTEGER, PRIMARY KEY(identity,model))""")
            db.execute("""INSERT INTO gemini_cooldown VALUES (?,?,?,?)
                ON CONFLICT(identity,model) DO UPDATE SET until=excluded.until, backoff=excluded.backoff
                WHERE excluded.until > gemini_cooldown.until""", (*key, until, backoff))
    except sqlite3.Error:
        # A busy database must not disable throttling inside this process.
        pass


def remaining(api_key, model,path=None):
    with _lock:
        until, _ = _load(_key(api_key, model),path)
        return max(0, math.ceil(until - time.time()))


def check(api_key, model,path=None):
    wait = remaining(api_key, model,path)
    if wait:
        raise RateLimited(wait)


def admit(api_key,model,path=None):
    check(api_key,model,path)
    api_quota.status(path or Settings().db_path,reserve=True)


def _delay(response, details):
    headers = getattr(response, "headers", None) or {}
    header = headers.get("Retry-After") or headers.get("retry-after","")
    if not isinstance(header,(str,int,float)):
        header=""
    try:
        seconds = float(header)
        if math.isfinite(seconds) and seconds > 0:
            return seconds
    except (TypeError, ValueError):
        try:
            return max(1, parsedate_to_datetime(header).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            pass
    match = re.search(r"""retryDelay['"]?\s*:\s*['"](\d+(?:\.\d+)?)s""", str(details))
    if match:
        return float(match[1])
    match = re.search(r"retry in (\d+(?:\.\d+)?)s",str(details),re.I)
    return float(match[1]) if match else 0


def note_limit(api_key, model, response=None, details=None,path=None):
    key = _key(api_key, model)
    delay = _delay(response, details)
    if not math.isfinite(delay):
        delay = 0
    with _lock:
        now = time.time()
        until, previous = _load(key,path)
        backoff = 30 if now > until + 300 or not previous else min(300, previous * 2)
        _store(key, max(until, now + max(1, delay or backoff)), backoff,path)
    return RateLimited(remaining(api_key, model,path))


def handle_error(api_key, model, exc,path=None):
    if isinstance(exc, RateLimited):
        return
    response = getattr(exc, "response", None)
    if category(exc) == "quota_429":
        raise note_limit(api_key, model, response, getattr(exc, "details", None) or str(exc),path) from None


def category(exc):
    """Stable diagnostic labels only. Never persist provider text or URLs."""
    if isinstance(exc, api_quota.BudgetExceeded):
        return "local_limit"
    if isinstance(exc, api_quota.BudgetUnavailable):
        return "quota_unavailable"
    code = getattr(exc, "status_code", None) or getattr(getattr(exc,"response",None),"status_code",None) or getattr(exc,"code",None)
    if str(code).isdigit():
        code=int(code)
    if code != 429 and isinstance(code,int) and 400 <= code <= 599:
        return f"http_{code}"
    if isinstance(exc, RateLimited) or code == 429 or re.search(r"\b429\b|RESOURCE_EXHAUSTED|Too Many Requests", str(exc)):
        return "quota_429"
    if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
        return "timeout"
    if isinstance(exc, ConnectionError) or "connect" in type(exc).__name__.lower():
        return "connection"
    match=re.match(r"(?:HTTP(?: Error)?[ :]+)?([45]\d\d)\b",str(exc),re.I)
    if match:
        return "http_"+match[1]
    for label,status in (("NOT_FOUND",404),("UNAUTHENTICATED",401),("PERMISSION_DENIED",403),("INVALID_ARGUMENT",400)):
        if label in str(exc):
            return f"http_{status}"
    return "provider_error"


def transient(exc):
    return category(exc) in ("connection","timeout","http_408","http_500","http_502","http_503","http_504")
