"""Durable job queue, worker heartbeat and consistent SQLite snapshots."""
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from config.settings import Settings
from src.ffmpeg_tools import resolve_ffmpeg

logger = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS ops_jobs(
 id INTEGER PRIMARY KEY,kind TEXT,topic TEXT,format TEXT,dry INTEGER,status TEXT,
 tries INTEGER DEFAULT 0,due REAL,updated REAL,result TEXT DEFAULT '',error TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS ops_ready ON ops_jobs(status,due);
CREATE TABLE IF NOT EXISTS research_jobs(job INTEGER PRIMARY KEY,region TEXT,language TEXT,profile TEXT);
CREATE TABLE IF NOT EXISTS video_resume(job INTEGER PRIMARY KEY, script TEXT, folder TEXT);
CREATE TABLE IF NOT EXISTS ops_state(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE IF NOT EXISTS ops_usage(
 id INTEGER PRIMARY KEY,at REAL,model TEXT,operation TEXT,input_tokens INTEGER,
 output_tokens INTEGER,usd REAL,failed INTEGER);
CREATE INDEX IF NOT EXISTS ops_period ON ops_usage(at);
CREATE TABLE IF NOT EXISTS ops_prices(model TEXT PRIMARY KEY,input_rate REAL,output_rate REAL);
"""


class VideoReviewRequired(RuntimeError):
    """Local output needs inspection before delivery."""


class DeliveryUnconfirmed(RuntimeError):
    """A configured destination did not confirm delivery. Never re-post automatically."""


class Ops:
    def __init__(self, cfg=None):
        self.cfg = cfg or Settings()
        self.path = Path(self.cfg.db_path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.folder = self.path.parent / (self.path.name + ".backups")
        with self.db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path,timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def state(self, key, value):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO ops_state VALUES(?,?)",(key,str(value)))

    def enqueue(self, kind, topic="", fmt="short"):
        if kind not in ("video","script","report","backup") or fmt not in ("short","long"):
            raise ValueError("Unknown job")
        if kind in ("script","video") and not topic.strip():
            raise ValueError("Enter a topic")
        now = time.time()
        with self.db() as db:
            return db.execute("""INSERT INTO ops_jobs(kind,topic,format,dry,status,due,updated)
                VALUES(?,?,?,?,'queued',?,?)""",(kind,topic.strip(),fmt,int(self.cfg.dry_run),now,now)).lastrowid

    def enqueue_research(self,item,profile="short"):
        """Snapshot research preferences and keep all research renders local."""
        if profile not in ("short","reels","long") or not item["topic"].strip():
            raise ValueError("Invalid research render")
        now = time.time()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            params = (item["topic"],item["region"],item["language"],profile)
            old = db.execute("""SELECT j.id FROM ops_jobs j JOIN research_jobs r ON r.job=j.id
                WHERE j.topic=? AND r.region=? AND r.language=? AND r.profile=?
                AND j.status IN ('queued','running','retry','publishing')""",params).fetchone()
            if old:
                return old[0]
            job = db.execute("""INSERT INTO ops_jobs(kind,topic,format,dry,status,due,updated)
                VALUES('video',?,?,1,'queued',?,?)""",
                (item["topic"],"long" if profile=="long" else "short",now,now)).lastrowid
            db.execute("INSERT INTO research_jobs VALUES(?,?,?,?)",(job,*params[1:]))
            return job

    def jobs(self, limit=50):
        with self.db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM ops_jobs ORDER BY id DESC LIMIT ?",(limit,))]

    def action(self, job_id, action):
        with self.db() as db:
            if action == "cancel":
                return db.execute("UPDATE ops_jobs SET status='cancelled',updated=? WHERE id=? AND status IN ('queued','retry')",
                                  (time.time(),job_id)).rowcount
            if action == "retry":
                return db.execute("UPDATE ops_jobs SET status='queued',tries=0,due=0,error='',updated=? WHERE id=? AND status='failed' AND kind!='publish'",
                                  (time.time(),job_id)).rowcount
            raise ValueError("Unknown action")

    def recover(self):
        # Called only after acquiring the exclusive worker lock.
        with self.db() as db:
            db.execute("""UPDATE ops_jobs SET status=CASE WHEN status='publishing' THEN 'review'
                WHEN tries>=3 THEN 'failed' ELSE 'retry' END,error='Worker interrupted',updated=?
                WHERE status IN ('running','publishing')""",(time.time(),))

    def claim(self, delivery=None):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT id FROM ops_jobs WHERE status IN ('queued','retry')
                AND due<=? AND (? IS NULL OR (kind='publish')=?) ORDER BY due,id LIMIT 1""",
                (time.time(),delivery,delivery)).fetchone()
            if not row:
                return None
            db.execute("UPDATE ops_jobs SET status='running',tries=tries+1,updated=?,error='' WHERE id=?",
                       (time.time(),row[0]))
            return dict(db.execute("SELECT * FROM ops_jobs WHERE id=?", (row[0],)).fetchone())

    def publishing(self, job_id, video):
        with self.db() as db:
            db.execute("UPDATE ops_jobs SET status='publishing',result=?,updated=? WHERE id=?",
                       (str(video),time.time(),job_id))

    def process_one(self, execute, delivery=None):
        job = self.claim(delivery)
        if not job:
            return False
        try:
            result = execute(job)
        except Exception as exc:
            with self.db() as db:
                stage = db.execute("SELECT status FROM ops_jobs WHERE id=?", (job["id"],)).fetchone()[0]
                if stage=="publishing":
                    status = "review"
                elif job["kind"]=="publish" and isinstance(exc,ValueError):
                    status = "failed"
                else:
                    status = "retry" if job["tries"]<3 else "failed"
                db.execute("UPDATE ops_jobs SET status=?,error=?,due=?,updated=? WHERE id=?",
                           (status,str(exc) if job["kind"]=="publish" and type(exc) is ValueError else type(exc).__name__,
                            time.time()+30*2**(job["tries"]-1),time.time(),job["id"]))
            logger.warning("Job %s %s (%s)",job["id"],status,type(exc).__name__)
        else:
            with self.db() as db:
                db.execute("UPDATE ops_jobs SET status='done',result=?,updated=? WHERE id=?",
                           (str(result),time.time(),job["id"]))
        return True

    def execute(self, job):
        from config.settings import live_settings
        from database.db import VideoBrainDB
        from modules.gemini_client import GeminiBrain
        from modules.script_generator import ScriptGenerator
        from modules.weekly_report import WeeklyReportEngine
        from main_pipeline import run_from_script
        cfg = live_settings()
        if cfg.db_path.resolve() != self.path.resolve():
            raise RuntimeError("Restart worker after DB_PATH changes")
        cfg.dry_run = bool(job["dry"]) or cfg.dry_run
        if job["kind"] == "publish":
            from modules.video_calendar import Calendar
            return Calendar(cfg).publish(job)
        if job["kind"] == "backup":
            return self.backup()
        if job["kind"] == "report":
            return WeeklyReportEngine(cfg).generate_weekly_report(send_telegram=False)["pdf_path"]
        from modules.script_generator import GeneratedScript
        with self.db() as db:
            research = db.execute("SELECT * FROM research_jobs WHERE job=?",(job["id"],)).fetchone()
            resume = db.execute("SELECT script,folder FROM video_resume WHERE job=?",(job["id"],)).fetchone()
        if research:
            from dataclasses import replace
            cfg = replace(cfg,dry_run=True,video_profile=research["profile"],trend_region=research["region"],
                          content_language=research["language"],channel_niche=job["topic"])
        if resume:
            script = GeneratedScript.model_validate_json(resume["script"])
            folder = resume["folder"]
        else:
            brain = GeminiBrain(cfg.gemini_api_key,cfg.gemini_model)
            script = ScriptGenerator(cfg, VideoBrainDB(self.path),brain).generate(
                topic=job["topic"],video_format=job["format"])
            if job["kind"] == "script":
                return script.model_dump_json()
            folder = "job_"+str(job["id"])+"_"+uuid.uuid4().hex[:12]
            with self.db() as db:
                db.execute("INSERT INTO video_resume VALUES(?,?,?)",(job["id"],script.model_dump_json(),folder))
        out = run_from_script(script,job["topic"],cfg,resume_dir=cfg.output_dir/folder,
            before_publish=lambda video: self.publishing(job["id"],video))
        if out["review"] and not cfg.dry_run:
            raise VideoReviewRequired()
        delivered = {r["platform"] for r in out["published"]}
        if not cfg.dry_run:
            expected = set()
            if cfg.youtube_token_file.is_file():
                expected.add("youtube")
            if cfg.fb_page_id and cfg.fb_page_access_token:
                expected.add("facebook")
            if cfg.telegram_bot_token and cfg.telegram_chat_id:
                expected.add("telegram")
            if expected - delivered:
                raise DeliveryUnconfirmed()
        return json.dumps({"file":out["video_path"],"platforms":sorted(delivered)})

    def snapshots(self):
        return sorted(self.folder.glob("snapshot-*.sqlite"),reverse=True)

    def backup(self):
        self.folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        target = self.folder / f"snapshot-{stamp}.sqlite"
        fd, name = tempfile.mkstemp(dir=self.folder)
        os.close(fd)
        try:
            dest = sqlite3.connect(name)
            try:
                with self.db() as source:
                    source.backup(dest,pages=256)
                if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("Snapshot verification failed")
            finally:
                dest.close()
            os.replace(name,target)
            for old in self.snapshots()[7:]:
                old.unlink(missing_ok=True)
            self.state("backup_error","")
            return target
        finally:
            Path(name).unlink(missing_ok=True)

    def daily_backup(self):
        snapshots = self.snapshots()
        if not snapshots or time.time()-snapshots[0].stat().st_mtime >= 86400:
            self.backup()

    def health(self):
        with self.db() as db:
            status = dict(db.execute("SELECT key,value FROM ops_state"))
            queue = dict(db.execute("SELECT status,count(*) FROM ops_jobs GROUP BY status"))
        snapshots = self.snapshots()
        last = snapshots[0].stat().st_mtime if snapshots else 0
        return {"database":"ok","worker":time.time()-float(status.get("heartbeat",0))<30,
                "ffmpeg":bool(resolve_ffmpeg()),"disk_free_gb":round(shutil.disk_usage(self.path.parent).free/1e9,2),
                "last_backup":last,"backup_error":status.get("backup_error",""),"queue":queue}

    def set_price(self, model, incoming, outgoing):
        import math
        if not model.strip() or not all(math.isfinite(n) and n>=0 for n in (incoming,outgoing)):
            raise ValueError("Invalid price")
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO ops_prices VALUES(?,?,?)",(model.strip(),incoming,outgoing))

    def record(self, model, operation, incoming, outgoing, failed):
        with self.db() as db:
            rate = db.execute("SELECT input_rate,output_rate FROM ops_prices WHERE model=?",(model,)).fetchone()
            usd = None
            if rate and incoming is not None and outgoing is not None:
                usd = (rate[0]*incoming + rate[1]*outgoing)/1_000_000
            db.execute("INSERT INTO ops_usage(at,model,operation,input_tokens,output_tokens,usd,failed) VALUES(?,?,?,?,?,?,?)",
                       (time.time(),model,operation,incoming,outgoing,usd,int(failed)))

    def usage(self, days=30):
        with self.db() as db:
            return [dict(r) for r in db.execute("""SELECT model,operation,count(*) calls,sum(failed) failures,
                sum(input_tokens) input_tokens,sum(output_tokens) output_tokens,sum(usd) estimated_usd,
                count(*)-count(usd) unpriced FROM ops_usage WHERE at>=? GROUP BY model,operation""",
                (time.time()-days*86400,))]
