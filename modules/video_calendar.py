"""Schedule an inspected file for one or more explicit channel destinations."""
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from modules.operations import Ops, DeliveryUnconfirmed
from modules.output_media import output_video
from modules.publisher import PlatformPublisher
from modules.video_checks import VideoLibrary, digest

ACCOUNT_DIR = Path(__file__).resolve().parents[1]/"credentials"/"video_accounts"


def account_path(key):
    if not re.fullmatch("[a-f0-9]{32}",key):
        raise ValueError("Invalid account ID")
    return ACCOUNT_DIR/(key+".json")


def account_settings(cfg, key, platform, target):
    if key == "default":
        current = cfg.youtube_channel_id if platform=="youtube" else cfg.fb_page_id
        if current != target:
            raise ValueError("Default account changed")
        return cfg
    path = account_path(key)
    if platform == "youtube":
        if not path.is_file():
            raise ValueError("YouTube authorization missing")
        return replace(cfg,youtube_channel_id=target,youtube_token_file=path)
    return replace(cfg,fb_page_id=target,fb_page_access_token=json.loads(path.read_text())["token"])


@dataclass(frozen=True)
class UploadMetadata:
    title: str
    description: str
    format: str
    hashtags: tuple = ()
    tags: tuple = ()


class Calendar:
    def __init__(self,cfg):
        self.cfg = cfg
        self.ops = Ops(cfg)
        self.library = VideoLibrary(cfg)
        with self.ops.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS publishing_accounts(
                key TEXT PRIMARY KEY,label TEXT,platform TEXT,target TEXT,active INTEGER DEFAULT 1,
                UNIQUE(platform,target));
            CREATE TABLE IF NOT EXISTS video_schedule(
                job INTEGER PRIMARY KEY,path TEXT,sha TEXT,title TEXT,description TEXT,account TEXT,
                label TEXT,platform TEXT,target TEXT,scheduled REAL);
            CREATE INDEX IF NOT EXISTS schedule_target ON video_schedule(sha,platform,target);
            """)

    def accounts(self):
        with self.ops.db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM publishing_accounts ORDER BY label")]
        for platform, target, ready in (("youtube",self.cfg.youtube_channel_id,self.cfg.youtube_token_file.is_file()),
                                        ("facebook",self.cfg.fb_page_id,bool(self.cfg.fb_page_access_token))):
            if ready and target and not any(r["platform"]==platform and r["target"]==target for r in rows):
                rows.append(dict(key="default",label="Default "+platform,platform=platform,target=target,active=1))
        return rows

    def add_account(self,platform,label,target,secret):
        if platform not in ("youtube","facebook") or not label.strip() or not secret.strip():
            raise ValueError("Provide an account label and credentials")
        target = target.strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,100}" if platform=="youtube" else r"[0-9]{3,30}",target):
            raise ValueError("Invalid channel or page ID")
        if any(row["target"]==target and row["platform"]==platform for row in self.accounts()):
            raise ValueError("This channel or Page is already configured")
        if platform == "youtube":
            try:
                data = json.loads(secret)
            except ValueError:
                raise ValueError("Upload a YouTube OAuth token JSON file") from None
            if not isinstance(data,dict) or not all(data.get(k) for k in ("client_id","client_secret","refresh_token")):
                raise ValueError("Expected an authorized user token with refresh credentials")
            data["token_uri"] = "https://oauth2.googleapis.com/token"
        else:
            data = {"token":secret.strip()}
        ACCOUNT_DIR.mkdir(exist_ok=True,parents=True,mode=0o700)
        key = uuid.uuid4().hex
        path = account_path(key)
        with os.fdopen(os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),"w") as stream:
            json.dump(data,stream)
        try:
            with self.ops.db() as db:
                db.execute("INSERT INTO publishing_accounts VALUES(?,?,?,?,1)",(key,label.strip(),platform,target))
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return key

    def manage(self,key,action):
        path = account_path(key)
        with self.ops.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("""SELECT 1 FROM video_schedule s JOIN ops_jobs j ON j.id=s.job
                    WHERE s.account=? AND j.status IN ('running','publishing')""",(key,)).fetchone():
                raise ValueError("Wait for active delivery to finish")
            if action in ("remove","disable"):
                db.execute("""UPDATE ops_jobs SET status='cancelled',updated=? WHERE status IN ('queued','retry')
                    AND id IN (SELECT job FROM video_schedule WHERE account=?)""",(time.time(),key))
            if action == "remove":
                db.execute("DELETE FROM publishing_accounts WHERE key=?",(key,))
            elif action in ("enable","disable"):
                db.execute("UPDATE publishing_accounts SET active=? WHERE key=?",(int(action=="enable"),key))
            else:
                raise ValueError("Unknown account action")
        if action=="remove":
            path.unlink(missing_ok=True)

    def schedule(self,relative,sha,title,description,accounts,when,local=False):
        if not title.strip() or not accounts or when<=time.time():
            raise ValueError("Choose a future time, title and at least one destination")
        path = self.cfg.output_dir / relative
        if output_video(self.cfg.output_dir,path).as_posix()!=relative or digest(path)!=sha:
            raise ValueError("File changed. Inspect it again.")
        details = self.library.details(relative)
        if not details or details["sha"]!=sha or details["blockers"] or not details["evidence"]:
            raise ValueError("Resolve technical blockers and document media rights first")
        available = self.accounts()
        dry = int(local or self.cfg.dry_run)
        jobs = []
        with self.ops.db() as db:
            db.execute("BEGIN IMMEDIATE")
            for account in accounts:
                if account not in available or not account["active"]:
                    raise ValueError("Account unavailable")
                platform,target = account["platform"],account["target"]
                if any(r["platform"]==platform and r["target"] in (None,target) for r in details["published"]):
                    raise ValueError("This video was already published to this destination")
                if db.execute("""SELECT 1 FROM video_schedule s JOIN ops_jobs j ON j.id=s.job
                    WHERE sha=? AND platform=? AND target=? AND
                    (j.status IN ('queued','retry','running','publishing','review') OR (j.status='done' AND j.dry=0))""",
                    (sha,platform,target)).fetchone():
                    raise ValueError("Already scheduled or delivered for this account")
                fmt = "short" if details["height"]>details["width"] else "long"
                job = db.execute("""INSERT INTO ops_jobs(kind,topic,format,dry,status,due,updated)
                        VALUES('publish',?,?,?,'queued',?,?)""",(title.strip(),fmt,dry,when,time.time())).lastrowid
                db.execute("INSERT INTO video_schedule VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (job,relative,sha,title.strip(),description.strip(),account["key"],account["label"],platform,target,when))
                jobs.append(job)
        return jobs

    def entries(self):
        with self.ops.db() as db:
            return [dict(r) for r in db.execute("""SELECT s.*,j.status,j.dry,j.error,j.result FROM video_schedule s
                    JOIN ops_jobs j ON j.id=s.job ORDER BY s.scheduled""")]

    def publish(self,job):
        with self.ops.db() as db:
            entry = db.execute("SELECT * FROM video_schedule WHERE job=?",(job["id"],)).fetchone()
        if not entry or time.time() < entry["scheduled"] or time.time()-entry["scheduled"]>900:
            raise ValueError("Outside publishing window")
        platform,target,key = entry["platform"],entry["target"],entry["account"]
        if not any(a["active"] and a["key"]==key and a["platform"]==platform and a["target"]==target for a in self.accounts()):
            raise ValueError("Account unavailable")
        cfg = account_settings(self.cfg,key,platform,target)
        path = cfg.output_dir/entry["path"]
        output_video(cfg.output_dir,path)
        report = self.library.details(entry["path"])
        if not report or not report["evidence"] or report["blockers"] or entry["sha"]!=report["sha"] or digest(path)!=entry["sha"]:
            raise ValueError("Content or rights changed")
        if any(r["platform"]==platform and r["target"] in (target,None) for r in report["published"]):
            raise ValueError("Already published")
        if job["dry"]:
            return "Dry run · verified, no upload"
        if cfg.dry_run:
            raise ValueError("Live publishing disabled")
        script = UploadMetadata(entry["title"],entry["description"] or entry["title"],job["format"])
        publisher = PlatformPublisher(cfg,self.library.db)
        self.ops.publishing(job["id"],path)
        if platform=="youtube":
            external = publisher.upload_youtube(script,path,expected_channel=target)
        else:
            external = publisher.upload_facebook(script,path)
        if not external:
            raise DeliveryUnconfirmed()
        row = self.library.db.insert_video(platform,external,script.format,entry["title"],entry["title"],
                                          script.title,str(path))
        self.library.delivery(row,key,target,entry["sha"])
        return str(external)
