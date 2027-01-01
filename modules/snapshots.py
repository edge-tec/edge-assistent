"""Check standalone worker snapshots and recover to an unused file."""
import argparse
import os
import shutil
import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=64)
def _valid(path, identity):
    # Worker snapshots are closed, self-contained files. Never replay sidecars.
    try:
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            db.execute("SELECT id,status FROM ops_jobs LIMIT 0")
            db.execute("SELECT key,value FROM ops_state LIMIT 0")
            return db.execute("PRAGMA integrity_check").fetchall()==[("ok",)]
    except sqlite3.Error:
        return False


def verified(path):
    path=Path(path).absolute()
    try:
        if path.is_symlink() or not path.is_file():
            return False
        st=path.stat()
        return _valid(path,(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns))
    except OSError:
        return False


def recover_copy(source,target):
    """Never overwrite an existing database or mix it with stale SQLite logs."""
    target=Path(target)
    if not verified(source):
        raise ValueError("Invalid application snapshot")
    for suffix in ("-wal","-shm","-journal"):
        if os.path.lexists(str(target)+suffix):
            raise FileExistsError("SQLite sidecar exists. Choose a fresh path.")
    with Path(source).open("rb") as src:
        fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        try:
            with os.fdopen(fd,"wb") as dest:
                shutil.copyfileobj(src,dest)
                dest.flush()
                os.fsync(dest.fileno())
            if not verified(target):
                raise ValueError("Recovered file failed verification")
        except BaseException:
            target.unlink(missing_ok=True)
            raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    parser.add_argument("--copy-to",type=Path)
    args=parser.parse_args()
    if not verified(args.snapshot):
        parser.error("Invalid application snapshot")
    if args.copy_to:
        try:
            recover_copy(args.snapshot,args.copy_to)
        except (OSError,ValueError) as exc:
            parser.error(str(exc))
    print("Verified",args.copy_to or args.snapshot)


if __name__=="__main__":
    main()
