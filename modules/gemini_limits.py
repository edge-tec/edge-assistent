"""Share Gemini cooldowns between the API, dashboard and worker via their local database."""
import hashlib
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


def _load(key):
    local = _limits.get(key, (0, 0))
    path = Settings().db_path
    if path.is_file():
        try:
            with sqlite3.connect(path, timeout=0.2) as db:
                row = db.execute("SELECT until, backoff FROM gemini_cooldown WHERE identity=? AND model=?", key).fetchone()
                if row and row[0] > local[0]:
                    return row
        except sqlite3.Error:
            # Fresh installations have no table until the first rate limit.
            pass
    return local


def _store(key, until, backoff):
    _limits[key] = (until, backoff)
    path = Settings().db_path
    if not path.is_file():
        return
    try:
        with sqlite3.connect(path, timeout=0.5) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS gemini_cooldown
                (identity BLOB, model TEXT, until REAL, backoff INTEGER, PRIMARY KEY(identity,model))""")
            db.execute("""INSERT INTO gemini_cooldown VALUES (?,?,?,?)
                ON CONFLICT(identity,model) DO UPDATE SET until=excluded.until, backoff=excluded.backoff
                WHERE excluded.until > gemini_cooldown.until""", (*key, until, backoff))
    except sqlite3.Error:
        # A busy database must not disable throttling inside this process.
        pass


def remaining(api_key, model):
    with _lock:
        until, _ = _load(_key(api_key, model))
        return max(0, math.ceil(until - time.time()))


def check(api_key, model):
    wait = remaining(api_key, model)
    if wait:
        raise RateLimited(wait)


def _delay(response, details):
    header = getattr(response, "headers", {}).get("Retry-After", "")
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
    return float(match[1]) if match else 0


def note_limit(api_key, model, response=None, details=None):
    key = _key(api_key, model)
    delay = _delay(response, details)
    with _lock:
        now = time.time()
        until, previous = _load(key)
        backoff = 30 if now > until + 300 or not previous else min(300, previous * 2)
        _store(key, max(until, now + max(1, delay or backoff)), backoff)
    return RateLimited(remaining(api_key, model))


def handle_error(api_key, model, exc):
    if isinstance(exc, RateLimited):
        return
    response = getattr(exc, "response", None)
    if (getattr(exc, "code", None) == 429 or getattr(response, "status_code", None) == 429
            or re.search(r"\b429\b|RESOURCE_EXHAUSTED|Too Many Requests", str(exc))):
        raise note_limit(api_key, model, response, getattr(exc, "details", None)) from None
