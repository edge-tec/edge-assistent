"""Single administrator, TOTP replay prevention and revocable opaque tokens."""
import base64
import getpass
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor.totp import TOTP

AUTH_PATH = Path(__file__).resolve().parents[1] / "credentials" / "admin.db"


_task_session = ContextVar("verified_admin_task", default=False)


@contextmanager
def admin_tasks(verified):
    """Only enter after verifying the admin request or local desktop connection."""
    marker = _task_session.set(verified)
    try:
        yield
    finally:
        _task_session.reset(marker)


def task_session():
    return _task_session.get()


def desktop():
    return os.getenv("EDGE_CLOUD_RUNTIME") != "1" and os.getenv("EDGE_DESKTOP_PROCESS") == "1" and os.getenv("APP_HOST") == "127.0.0.1"


def local_skip_auth() -> bool:
    flag = os.getenv("LOCAL_SKIP_AUTH", "").strip().lower() in ("1", "true", "yes")
    host = os.getenv("APP_HOST", "127.0.0.1").strip().lower()
    return os.getenv("EDGE_CLOUD_RUNTIME") != "1" and flag and host in ("127.0.0.1", "localhost", "::1")


def local_request(client_host, headers) -> bool:
    """Limit development access to direct loopback traffic."""
    local = {"localhost", "127.0.0.1", "::1"}
    if not (desktop() or local_skip_auth()) or client_host not in local:
        return False
    fields = {k.lower(): v for k, v in headers.items()}
    if any(k.startswith("x-forwarded-") or k in ("forwarded", "x-real-ip") for k in fields):
        return False
    try:
        host = urlsplit("//" + fields.get("host", ""))
        origin = urlsplit(fields["origin"]) if "origin" in fields else host
        if desktop():
            if host.port not in (8008,8501) or origin.port not in (8008,8501):
                return False
            if "origin" in fields and origin.scheme != "http":
                return False
            if fields.get("sec-fetch-site") == "cross-site" and "origin" not in fields:
                return False
        return host.hostname in local and origin.hostname in local and not host.username
    except ValueError:
        return False


@contextmanager
def store():
    AUTH_PATH.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    if not AUTH_PATH.exists():
        AUTH_PATH.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(AUTH_PATH, timeout=10)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS admin(id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB, digest BLOB, seed BLOB, last_step INTEGER, failures INTEGER, blocked REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS tokens(digest BLOB PRIMARY KEY, scope TEXT, expires REAL)")
            yield db
    finally:
        db.close()


def configured():
    with store() as db:
        return bool(db.execute("SELECT 1 FROM admin").fetchone())


def totp_enabled() -> bool:
    with store() as db:
        row = db.execute("SELECT seed FROM admin").fetchone()
        return bool(row and row[0])


def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256*1024**2)


def otp(seed, step):
    return TOTP(seed, 6, SHA1(), 30).generate(step * 30).decode()


def enroll_password_only(password, reset=False):
    if len(password) < 12 or len(password) > 256:
        raise ValueError(f"Password must be 12–256 characters (got {len(password)}).")
    salt = secrets.token_bytes(16)
    digest = derive(password, salt)
    with store() as db:
        if reset:
            db.execute("DELETE FROM admin")
            db.execute("DELETE FROM tokens")
        db.execute("INSERT INTO admin VALUES(1,?,?,?,0,0,0)", (salt, digest, b""))


def enroll(password, seed, code, reset=False):
    if len(password) < 12 or len(password) > 256:
        raise ValueError(f"Password must be 12–256 characters (got {len(password)}).")
    code = "".join(str(code).split())
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        raise ValueError("Enter a valid 6-digit numeric code from your authenticator app.")
    step = int(time.time()) // 30
    matched_step = next(
        (i for i in (step, step - 1, step + 1, step - 2, step + 2) if hmac.compare_digest(otp(seed, i), code)),
        None,
    )
    if matched_step is None:
        utc_now = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
        raise ValueError(
            f"6-digit code did not match (server UTC: {utc_now}). "
            "Check that server time and phone time match, and that you added the NEW secret shown above."
        )
    salt = secrets.token_bytes(16)
    digest = derive(password, salt)
    with store() as db:
        if reset:
            db.execute("DELETE FROM admin")
            db.execute("DELETE FROM tokens")
        db.execute("INSERT INTO admin VALUES(1,?,?,?,?,0,0)", (salt, digest, seed, matched_step))


def fingerprint(value):
    return hashlib.sha256(value.encode()).digest()


def issue(db, scope, seconds):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM tokens WHERE expires <= ?", (time.time(),))
    db.execute("INSERT INTO tokens VALUES(?,?,?)", (fingerprint(token), scope, time.time()+seconds))
    return token


def login(password, code=""):
    if not (1 <= len(password) <= 256):
        return None
    with store() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT salt,digest,seed,last_step,failures,blocked FROM admin").fetchone()
        now = time.time()
        if not row or row[5] > now:
            return None
        salt, digest, seed, last, failures, _ = row
        pw_ok = hmac.compare_digest(derive(password, salt), digest)
        if not seed:
            # Password-only mode (2-step disabled)
            if pw_ok:
                db.execute("UPDATE admin SET failures=0,blocked=0")
                return issue(db, "password_session", 8*3600)
        else:
            code = "".join(str(code or "").split())
            if len(code) == 6 and code.isascii() and code.isdigit():
                step = int(now) // 30
                valid = next((i for i in (step, step-1, step+1) if i > last and hmac.compare_digest(otp(seed, i), code)), None)
                if pw_ok and valid is not None:
                    db.execute("UPDATE admin SET failures=0,blocked=0,last_step=?", (valid,))
                    return issue(db, "password_session", 8*3600)
        failures += 1
        db.execute("UPDATE admin SET failures=?,blocked=?", (failures % 5, now+300 if failures >= 5 else 0))
        return None


def session_scope(token):
    if not token or len(token) > 128:
        return None
    with store() as db:
        row = db.execute("SELECT scope FROM tokens WHERE digest=? AND expires>?",
                         (fingerprint(token),time.time())).fetchone()
        return row[0] if row else None


def allowed(token, scope="admin"):
    actual = session_scope(token)
    return actual == scope or (scope == "admin" and actual == "password_session")


def revoke(token):
    with store() as db:
        db.execute("DELETE FROM tokens WHERE digest=?", (fingerprint(token),))


def media_grant(path):
    with store() as db:
        return issue(db, "media:"+path, 3600)


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["setup","reset","revoke-all"])
    parser.add_argument("--2fa", dest="use_2fa", action="store_true", help="Enable Google Authenticator 2-step TOTP")
    args = parser.parse_args()
    command = args.command
    if command == "revoke-all":
        with store() as db:
            db.execute("DELETE FROM tokens")
        return
    if configured() and command == "setup":
        raise SystemExit("Already enrolled. Use reset for account recovery.")
    if command == "reset" and input("Replace admin and revoke every session? Type RESET: ") != "RESET":
        return
    password = getpass.getpass("New admin password (12–256 characters): ")
    if len(password) < 12 or len(password) > 256:
        raise SystemExit(f"Password must be 12–256 characters (entered {len(password)}). Try again.")
    if password != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords differ.")
    if not args.use_2fa:
        enroll_password_only(password, command == "reset")
        print("Admin enrolled (password-only, 2-step disabled). Sign in with your password.")
        return
    seed = os.urandom(20)
    b32 = base64.b32encode(seed).decode()
    print(f"Server UTC time: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}")
    print("Add this secret to your authenticator (time-based, SHA1, 6 digits, 30s):")
    print(b32)
    for attempt in range(1, 4):
        try:
            code = input(f"Current 6-digit code (attempt {attempt}/3): ").strip()
            enroll(password, seed, code, command == "reset")
            print("Admin enrolled with 2FA. Sign in with the next code.")
            return
        except ValueError as exc:
            print(f"Error: {exc}")
            if attempt == 3:
                raise SystemExit(1)


if __name__ == "__main__":
    main()
