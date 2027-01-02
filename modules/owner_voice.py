"""One local owner profile per installation. Guest approval applies to one request."""
from contextlib import closing, contextmanager
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time

import numpy as np

from modules.speaker_encoder import embeddings, unit, UnclearVoice


class OwnerRequired(Exception):
    pass


def _path(cfg):
    return cfg.db_path.with_name(cfg.db_path.name+".speaker")


def enabled(cfg):
    path = _path(cfg)
    if not path.exists():
        return False
    try:
        with closing(sqlite3.connect(path,timeout=.5)) as db:
            return db.execute("SELECT 1 FROM owner").fetchone() is not None
    except sqlite3.Error:
        return True  # Never open a direct audio stream on a corrupt profile.


def _valid_center(raw):
    if not isinstance(raw,bytes) or len(raw)!=256*4:
        return False
    center=np.frombuffer(raw,"<f4")
    return bool(np.isfinite(center).all() and np.isclose(np.linalg.norm(center),1,atol=.001))


def ready(cfg):
    """Fail closed for missing, incomplete or unreadable profile data."""
    path = _path(cfg)
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.5)) as db:
            row = db.execute("SELECT center,length(salt),length(digest),floor,strict FROM owner WHERE id=1").fetchone()
        if not row or row[1:3] != (16,64) or not .86 <= round(row[3],6) <= .92 or row[4] not in (0,1):
            return False
        return _valid_center(row[0])
    except (sqlite3.Error,TypeError,ValueError,OSError):
        return False


def _digest(pin, salt):
    return hashlib.scrypt(pin.encode(),salt=salt,n=2**15,r=8,p=1,maxmem=64*1024**2)


def enroll(cfg, clips, pin, always_pin=False):
    if not re.fullmatch("[0-9]{6,12}",pin):
        raise ValueError("৬ থেকে ১২ অঙ্কের PIN দিন।")
    if len(clips)!=2 or clips[0]==clips[1]:
        raise ValueError("দুটি আলাদা রেকর্ডিং দিন।")
    a,b = [embeddings(c,enroll=True) for c in clips]
    refs = unit(np.stack([a.mean(0),b.mean(0)]))
    center = unit(refs.mean(0))
    quality = np.vstack([a,b]) @ center
    if speaker_change(a) or speaker_change(b) or refs[0]@refs[1] < .80 or quality.min() < .60:
        raise UnclearVoice("দুই নমুনার কণ্ঠ যথেষ্ট মেলেনি। একা ও শান্ত জায়গায় রেকর্ড করুন।")
    # A highly consistent enrollment should also require consistent later speech.
    floor = min(.92,max(.86,float(np.median(quality))-.025))
    salt = secrets.token_bytes(16)
    digest = _digest(pin,salt)
    path = _path(cfg)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.touch(mode=0o600,exist_ok=True)
    path.chmod(0o600)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS owner (
            id INTEGER PRIMARY KEY, center BLOB, salt BLOB, digest BLOB, strict INTEGER, floor REAL,
            failures INTEGER DEFAULT 0, blocked REAL DEFAULT 0)""")
        try:
            db.execute("INSERT INTO owner(id,center,salt,digest,strict,floor) VALUES(1,?,?,?,?,?)",
                       (center.astype("<f4").tobytes(),salt,digest,int(always_pin),floor))
        except sqlite3.IntegrityError:
            raise ValueError("আগের প্রোফাইল PIN দিয়ে সরিয়ে নিন।") from None


def profile_status(cfg):
    """UI status only. No speaker vectors, PIN material or challenge values."""
    if not ready(cfg):
        raise OwnerRequired("কণ্ঠের প্রোফাইল যাচাই করা যায়নি।")
    with closing(sqlite3.connect(_path(cfg))) as db:
        strict,blocked=db.execute("SELECT strict,blocked FROM owner WHERE id=1").fetchone()
        learned=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='baseline'").fetchone()
        return dict(strict=bool(strict),learned=bool(learned),locked=blocked>time.time())


def _invalidate_pending(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='checks'").fetchone():
        db.execute("DELETE FROM checks WHERE code!=''")


@contextmanager
def verified_profile(cfg,pin):
    """Keep PIN verification and profile changes in the same transaction."""
    if not ready(cfg):
        raise OwnerRequired("কণ্ঠের প্রোফাইল যাচাই করা যায়নি।")
    if not re.fullmatch("[0-9]{6,12}",pin):
        raise OwnerRequired("সঠিক মালিক PIN প্রয়োজন।")
    with closing(sqlite3.connect(_path(cfg))) as db, db:
        db.execute("PRAGMA secure_delete=ON")
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT salt,digest,failures,blocked FROM owner WHERE id=1").fetchone()
        if not row or time.time()<row[3]:
            raise OwnerRequired("যাচাই বন্ধ আছে। পাঁচ মিনিট পরে চেষ্টা করুন।")
        if hmac.compare_digest(_digest(pin,row[0]),row[1]):
            db.execute("UPDATE owner SET failures=0,blocked=0")
            yield db
            return
        count = row[2]+1
        db.execute("UPDATE owner SET failures=?,blocked=?", (count%5,time.time()+300 if count>=5 else 0))
    raise OwnerRequired("PIN মেলেনি। অনুমতি দেওয়া হয়নি।")


def confirm(cfg, pin, remove=False, *, strict=None, restore=False):
    if strict is not None and type(strict) is not bool:
        raise ValueError("PIN মোড ঠিক করুন।")
    if sum((bool(remove),strict is not None,bool(restore)))>1:
        raise ValueError("একবারে একটি পরিবর্তন করুন।")
    with verified_profile(cfg,pin) as db:
        if remove:
            db.execute("DELETE FROM owner")
            db.execute("DROP TABLE IF EXISTS baseline")
            db.execute("DROP TABLE IF EXISTS checks")
            db.execute("DROP TABLE IF EXISTS report_shortcuts")
        else:
            if strict is not None:
                db.execute("UPDATE owner SET strict=? WHERE id=1",(int(strict),))
                _invalidate_pending(db)
            if restore:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='baseline'").fetchone():
                    raise ValueError("ফেরানোর মতো নতুন নমুনা নেই।")
                original=db.execute("SELECT center FROM baseline WHERE id=1").fetchone()
                if not original or not _valid_center(original[0]):
                    raise OwnerRequired("মূল প্রোফাইল যাচাই করা যায়নি।")
                db.execute("UPDATE owner SET center=? WHERE id=1",original)
                db.execute("DROP TABLE baseline")
                _invalidate_pending(db)


def match_report(cfg, blob):
    if not ready(cfg):
        raise OwnerRequired("কণ্ঠের প্রোফাইল যাচাই করা যায়নি।")
    with closing(sqlite3.connect(_path(cfg))) as db:
        raw,floor = db.execute("SELECT center,floor FROM owner WHERE id=1").fetchone()
        original = raw
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='baseline'").fetchone():
            row = db.execute("SELECT center FROM baseline WHERE id=1").fetchone()
            if not row or not _valid_center(row[0]):
                raise OwnerRequired("মূল প্রোফাইল যাচাই করা যায়নি।")
            original = row[0]
    center = np.frombuffer(raw,"<f4")
    parts = embeddings(blob)
    # Require both a strong overall match and consistency across windows.
    if speaker_change(parts):
        raise OwnerRequired("একাধিক কণ্ঠের সম্ভাবনা। একা কথা বলুন।")
    scores = parts @ center
    candidate = unit(parts.mean(0))
    overall = float(candidate @ center)
    baseline = float(candidate @ np.frombuffer(original, "<f4"))
    mean, weakest = float(scores.mean()), float(scores.min())
    return {"matched": overall >= .90 and baseline >= .86 and mean >= floor and weakest >= .80,
            "baseline": baseline,
            "similarity": overall, "mean": mean, "floor": float(floor),
            "weakest": weakest, "windows": len(scores)}


def matches(cfg, blob):
    return match_report(cfg, blob)["matched"]


def authorize(cfg, blob, pin=""):
    if not enabled(cfg):
        return
    if pin:
        confirm(cfg,pin)
        return
    with closing(sqlite3.connect(_path(cfg))) as db:
        strict = db.execute("SELECT strict FROM owner WHERE id=1").fetchone()[0]
    if strict or not matches(cfg,blob):
        raise OwnerRequired("এই বক্তব্যের জন্য মালিকের অনুমতি প্রয়োজন।")


def speaker_change(parts):
    """Flag a sustained switch between two internally consistent adjacent groups."""
    # Windows overlap by ~50%. Skip up to two blended transition windows.
    for gap in (0,1,2):
        for i in range(2,len(parts)-1-gap):
            a,b = parts[i-2:i],parts[i+gap:i+gap+2]
            if a[0]@a[1] > .74 and b[0]@b[1] > .74 and np.max(a@b.T) < .68:
                return True
    return False


def speaker_segments(cfg, parts):
    """Diagnostic groups only, never used to grant access or identify a guest."""
    if not ready(cfg):
        return []
    with closing(sqlite3.connect(_path(cfg))) as db:
        raw,floor = db.execute("SELECT center,floor FROM owner WHERE id=1").fetchone()
    result = []
    for i,score in enumerate(parts @ np.frombuffer(raw,"<f4"),1):
        label = "মালিকের সঙ্গে মিল" if score>=max(.90,floor) else "অপরিচিত" if score<.75 else "অনিশ্চিত"
        if result and result[-1]["কণ্ঠ"] == label:
            result[-1]["শেষ অংশ"] = i
        else:
            result.append({"প্রথম অংশ":i,"শেষ অংশ":i,"কণ্ঠ":label})
    return result


def learn(cfg, blob, pin):
    confirm(cfg,pin)
    parts = embeddings(blob,enroll=True)
    sample = unit(parts.mean(0))
    with closing(sqlite3.connect(_path(cfg))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        raw,salt,digest = db.execute("SELECT center,salt,digest FROM owner").fetchone()
        if not hmac.compare_digest(_digest(pin,salt),digest):
            raise OwnerRequired("প্রোফাইল পরিবর্তন হয়েছে।")
        db.execute("CREATE TABLE IF NOT EXISTS baseline(id INTEGER PRIMARY KEY, center BLOB)")
        db.execute("INSERT OR IGNORE INTO baseline VALUES(1,?)",(raw,))
        anchor = np.frombuffer(db.execute("SELECT center FROM baseline WHERE id=1").fetchone()[0],"<f4")
        if speaker_change(parts) or sample@anchor < .91 or (parts@anchor).min() < .8:
            raise UnclearVoice("নমুনা মূল কণ্ঠের সঙ্গে যথেষ্ট মেলেনি।")
        updated = unit(.25*anchor + .60*np.frombuffer(raw,"<f4") + .15*sample)
        db.execute("UPDATE owner SET center=?",(updated.astype("<f4").tobytes(),))
        _invalidate_pending(db)


class Challenge(OwnerRequired):
    pass


def guard_required(cfg):
    return enabled(cfg) or os.getenv("EDGE_CLOUD_RUNTIME") == "1"


def verify_turn(cfg, blob, pin="", proof=None):
    """Require a fresh spoken response for every PIN-free owner turn."""
    cloud = os.getenv("EDGE_CLOUD_RUNTIME") == "1"
    if not enabled(cfg):
        if cloud:
            raise OwnerRequired("প্রথমে ড্যাশবোর্ডে মালিকের কণ্ঠ নিবন্ধন করুন।")
        return
    if pin:
        confirm(cfg,pin)
        if cloud and not matches(cfg,blob):
            raise OwnerRequired("মালিকের কণ্ঠ মেলেনি।")
        return
    from modules.local_voice import transcribe, digits
    from modules.speaker_encoder import decode
    with closing(sqlite3.connect(_path(cfg))) as db:
        policy = db.execute("SELECT salt,center,strict FROM owner WHERE id=1").fetchone()
    authorize(cfg,blob)
    key = hashlib.sha256(decode(blob).tobytes()).digest()
    with closing(sqlite3.connect(_path(cfg))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not policy or policy[2] or db.execute("SELECT salt,center,strict FROM owner WHERE id=1").fetchone()!=policy:
            raise OwnerRequired("প্রোফাইল পরিবর্তন হয়েছে। আবার বলুন।")
        db.execute("CREATE TABLE IF NOT EXISTS checks(key BLOB PRIMARY KEY, code TEXT, expires REAL)")
        db.execute("DELETE FROM checks WHERE expires<?",(time.time(),))
        row = db.execute("SELECT code FROM checks WHERE key=?",(key,)).fetchone()
        if row and not row[0]:
            raise OwnerRequired("পুরোনো রেকর্ডিং। PIN প্রয়োজন।")
        if not proof:
            code = str(10000 + secrets.randbelow(90000))
            db.execute("INSERT OR REPLACE INTO checks VALUES(?,?,?)",(key,code,time.time()+90))
        elif row:
            db.execute("UPDATE checks SET code='',expires=? WHERE key=?",(time.time()+86400,key))
    if not proof:
        raise Challenge(code)
    if row and proof != blob and matches(cfg,proof) and digits(transcribe(proof)) == row[0]:
        with closing(sqlite3.connect(_path(cfg))) as db:
            if db.execute("SELECT salt,center,strict FROM owner WHERE id=1").fetchone()==policy:
                return
    raise OwnerRequired("লাইভ যাচাই মেলেনি। PIN দিয়ে অনুমোদন করুন।")


def require_action(cfg,pin):
    if not ready(cfg):
        raise OwnerRequired("আগে কণ্ঠ সুরক্ষায় মালিকের PIN সেট করুন।")
    confirm(cfg,pin)
