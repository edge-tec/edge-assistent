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
from modules.snapshots import verified
from src.ffmpeg_tools import resolve_ffmpeg

logger = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS ops_jobs(
 id INTEGER PRIMARY KEY,kind TEXT,topic TEXT,format TEXT,dry INTEGER,status TEXT,
 tries INTEGER DEFAULT 0,due REAL,updated REAL,result TEXT DEFAULT '',error TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS video_steps(job INTEGER, step TEXT, payload TEXT, PRIMARY KEY(job,step));
CREATE TABLE IF NOT EXISTS task_events(id INTEGER PRIMARY KEY,job INTEGER,at REAL DEFAULT (CAST(strftime('%s','now') AS REAL)),kind TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS task_history ON task_events(job,id);
CREATE TRIGGER IF NOT EXISTS report_new AFTER INSERT ON ops_jobs BEGIN
 INSERT INTO task_events(job,kind,detail) VALUES(NEW.id,'job',NEW.status);
END;
CREATE TRIGGER IF NOT EXISTS report_change AFTER UPDATE OF status,error ON ops_jobs
 WHEN OLD.status!=NEW.status OR OLD.error!=NEW.error BEGIN
 INSERT INTO task_events(job,kind,detail) VALUES(NEW.id,'job',NEW.status || CASE WHEN NEW.error='' THEN '' ELSE ' · '|| NEW.error END);
END;
CREATE INDEX IF NOT EXISTS ops_ready ON ops_jobs(status,due);
CREATE TABLE IF NOT EXISTS studio_queue(job INTEGER PRIMARY KEY,options TEXT,stage TEXT,project TEXT);
CREATE TRIGGER IF NOT EXISTS report_stage AFTER UPDATE OF stage ON studio_queue WHEN OLD.stage!=NEW.stage BEGIN
 INSERT INTO task_events(job,kind,detail) VALUES(NEW.job,'stage',NEW.stage);
END;
CREATE TABLE IF NOT EXISTS research_jobs(job INTEGER PRIMARY KEY,region TEXT,language TEXT,profile TEXT);
CREATE TABLE IF NOT EXISTS video_resume(job INTEGER PRIMARY KEY, script TEXT, folder TEXT);
CREATE TABLE IF NOT EXISTS ops_state(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE IF NOT EXISTS ops_usage(
 id INTEGER PRIMARY KEY,at REAL,model TEXT,operation TEXT,input_tokens INTEGER,
 output_tokens INTEGER,usd REAL,failed INTEGER);
CREATE TABLE IF NOT EXISTS ops_call_outcome(
 usage_id INTEGER PRIMARY KEY REFERENCES ops_usage(id) ON DELETE CASCADE, reason TEXT NOT NULL);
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

    def activity(self, name, outcome, *, file="", error=""):
        """Terminal log only. Never re-run external actions from a report."""
        now = time.time()
        state = "failed" if error else "review" if outcome in ("pending","awaiting_approval","review","unconfirmed") else "done"
        with self.db() as db:
            db.execute("""INSERT INTO ops_jobs(kind,topic,format,dry,status,tries,due,updated,result,error)
                VALUES('activity',?,'',?,?,1,?,?,?,?)""",(name,int(self.cfg.dry_run),state,now,now,
                json.dumps({"outcome":outcome,"file":file},ensure_ascii=False),error))

    def enqueue(self, kind, topic="", fmt="short"):
        if kind not in ("video","script","report","backup") or fmt not in ("short","long"):
            raise ValueError("Unknown job")
        if kind in ("script","video") and not topic.strip():
            raise ValueError("Enter a topic")
        now = time.time()
        with self.db() as db:
            return db.execute("""INSERT INTO ops_jobs(kind,topic,format,dry,status,due,updated)
                VALUES(?,?,?,?,'queued',?,?)""",(kind,topic.strip(),fmt,int(self.cfg.dry_run),now,now)).lastrowid

    def enqueue_video(self, topic, fmt, script=None, resume_dir=None):
        """Persist UI editing choices without copying keys or destinations into job metadata."""
        now = time.time()
        options = {key:getattr(self.cfg,key) for key in ("content_language","video_skill","video_profile","transition","footage_only")}
        with self.db() as db:
            jid = db.execute("""INSERT INTO ops_jobs(kind,topic,format,dry,status,due,updated)
                       VALUES('video',?,?,?,'queued',?,?)""",(topic.strip(),fmt,int(self.cfg.dry_run),now,now)).lastrowid
            db.execute("INSERT INTO video_steps VALUES(?, 'options', ?)",(jid,json.dumps(options)))
            if script is not None:
                doc = script.model_dump()
                doc["_skills"] = script._skills
                folder = f"job_{jid}_{uuid.uuid4().hex[:12]}"
                if resume_dir:
                    path = Path(resume_dir).resolve()
                    if not self.cfg.dry_run or path.parent != self.cfg.output_dir.resolve():
                        raise ValueError("Invalid local resume directory")
                    folder = path.name
                db.execute("INSERT INTO video_resume VALUES(?,?,?)",(jid,json.dumps(doc),folder))
        return jid

    def enqueue_studio(self, topic="", *, channel_name="Main Channel", niche="", language="Bangla",
                       publishing_mode="approval_required", render_media=True, playlist_id="", publish_at=""):
        from modules.youtube_studio_engine import PUBLISHING_MODES
        if publishing_mode not in PUBLISHING_MODES or not channel_name.strip():
            raise ValueError("Choose a channel and publishing mode")
        live = publishing_mode == "fully_autonomous" and not self.cfg.dry_run
        if live and (not render_media or not self.cfg.youtube_channel_id or not self.cfg.youtube_token_file.is_file()):
            raise ValueError("Live upload requires rendering, YOUTUBE_CHANNEL_ID and connected YouTube credentials")
        if publish_at:
            when = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
            if not when.tzinfo or when <= datetime.now(timezone.utc):
                raise ValueError("Use a future time including timezone")
        options = dict(channel_name=channel_name.strip(), niche=niche.strip() or self.cfg.channel_niche,
                       language=language, publishing_mode=publishing_mode, render_media=render_media,
                       playlist_id=playlist_id, publish_at=publish_at, destination=self.cfg.youtube_channel_id)
        now = time.time()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("""SELECT j.id FROM ops_jobs j JOIN studio_queue s ON s.job=j.id
                WHERE topic=? AND dry=? AND options=? AND status IN ('queued','running','retry','publishing','review')
                ORDER BY j.id DESC LIMIT 1""", (topic.strip(), int(self.cfg.dry_run), json.dumps(options))).fetchone()
            if previous:
                return previous[0]
            jid = db.execute("""INSERT INTO ops_jobs(kind,topic,format,dry,status,due,updated)
                VALUES('studio',?,'long',?,'queued',?,?)""",
                (topic.strip(), int(self.cfg.dry_run), now, now)).lastrowid
            db.execute("INSERT INTO studio_queue VALUES(?,?,?,?)", (jid,json.dumps(options),"QUEUED",""))
            return jid

    def run_studio(self, cfg, job):
        from modules.youtube_studio_engine import AutonomousYouTubeStudio
        jid = job["id"]
        with self.db() as db:
            options = json.loads(db.execute("SELECT options FROM studio_queue WHERE job=?", (jid,)).fetchone()[0])
            selected = db.execute("SELECT value FROM ops_state WHERE key=?", (f"studio_topic:{jid}",)).fetchone()
        destination = options.pop("destination")
        live = options["publishing_mode"] == "fully_autonomous" and not cfg.dry_run
        if live and (not destination or cfg.youtube_channel_id != destination or not cfg.youtube_token_file.is_file()):
            raise ValueError("Check YouTube destination")
        def progress(project, stage):
            with self.db() as db:
                db.execute("UPDATE studio_queue SET stage=?,project=? WHERE job=?", (stage, project, jid))
                db.execute("UPDATE ops_jobs SET updated=?, result=? WHERE id=?", (time.time(), project, jid))
                if stage == "TOPIC_SELECTED":
                    db.execute("""INSERT OR IGNORE INTO ops_state(key,value)
                                  SELECT ?,topic FROM yt_studio_projects WHERE project_id=?""",
                               (f"studio_topic:{jid}",project))
                if stage == "UPLOADING":
                    if not live or not db.execute("""UPDATE ops_jobs SET status='publishing'
                            WHERE id=? AND status='running'""", (jid,)).rowcount:
                        raise RuntimeError("Upload already claimed or disabled")
        studio = AutonomousYouTubeStudio(cfg)
        with self.db() as db:
            studio.resume_id = db.execute("SELECT project FROM studio_queue WHERE job=?",(jid,)).fetchone()[0]
        studio.on_stage = progress
        report = studio.run_project(topic=selected[0] if selected else job["topic"], **options)
        if report["publishing_status"] == "BLOCKED" or (options["render_media"] and not report["final_video_file"]):
            raise VideoReviewRequired("Check studio QA and rendered files")
        if live and not report.get("youtube_video_id"):
            raise DeliveryUnconfirmed("Upload not confirmed")
        return json.dumps(report, ensure_ascii=False)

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
            return [dict(r) for r in db.execute("SELECT j.*,s.stage,s.project FROM ops_jobs j LEFT JOIN studio_queue s ON s.job=j.id ORDER BY j.id DESC LIMIT ?",(limit,))]

    def action(self, job_id, action):
        with self.db() as db:
            if action == "cancel":
                return db.execute("UPDATE ops_jobs SET status='cancelled',updated=? WHERE id=? AND status IN ('queued','retry')",
                                  (time.time(),job_id)).rowcount
            if action == "retry":
                return db.execute("UPDATE ops_jobs SET status='queued',tries=0,due=0,error='',updated=? WHERE id=? AND status='failed' AND kind NOT IN ('publish','activity')",
                                  (time.time(),job_id)).rowcount
            raise ValueError("Unknown action")

    def resolve_studio_review(self, jid, uploaded):
        # Operator must inspect YouTube first. A negative answer cancels without a new upload.
        with self.db() as db:
            return db.execute("""UPDATE ops_jobs SET status=?,updated=?,error=''
                   WHERE id=? AND kind='studio' AND status='review'""",
                   ("done" if uploaded else "cancelled",time.time(),jid)).rowcount

    def recover(self):
        # Called only after acquiring the exclusive worker lock.
        with self.db() as db:
            db.execute("""UPDATE ops_jobs SET status=CASE WHEN status='publishing' THEN 'review'
                WHEN kind IN ('video','episode','studio') THEN 'retry' WHEN tries>=3 THEN 'failed' ELSE 'retry' END,error='Worker interrupted',updated=?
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
        from modules.video_providers import active_job, ProvidersWaiting, InterruptedRender
        marker = active_job.set((self,job["id"]))
        try:
            result = execute(job)
        except Exception as exc:
            import subprocess
            import requests
            from modules.api_quota import BudgetExceeded, BudgetUnavailable
            from modules.gemini_limits import RateLimited
            from modules.media_engine import MissingVisuals
            with self.db() as db:
                stage = db.execute("SELECT status FROM ops_jobs WHERE id=?", (job["id"],)).fetchone()[0]
                if stage=="running" and job["kind"] in ("script","video","studio","episode") and isinstance(exc,BudgetExceeded):
                    db.execute("""UPDATE ops_jobs SET status='retry',tries=tries-1,error='Local quota',
                        due=?,updated=? WHERE id=?""",(time.time()+max(1,exc.seconds),time.time(),job["id"]))
                    return True
                recoverable = isinstance(exc,(ProvidersWaiting,RateLimited,MissingVisuals,InterruptedRender))
                if job["kind"] in ("studio","episode","video") and isinstance(exc,(
                        TimeoutError, ConnectionError, requests.Timeout, requests.ConnectionError,
                        subprocess.TimeoutExpired, subprocess.CalledProcessError, BudgetUnavailable)):
                    recoverable = True
                if isinstance(exc,OSError) and exc.errno in (11,12,24,28):
                    recoverable = True
                if stage=="running" and recoverable:
                    delay = min(3600,60*2**min(6,job["tries"]-1))
                    if isinstance(exc,MissingVisuals) and getattr(exc,"stock_reset",0):
                        delay = exc.stock_reset
                    db.execute("""UPDATE ops_jobs SET status='retry',error=?,due=?,updated=? WHERE id=?""",
                        (type(exc).__name__,time.time()+max(delay,getattr(exc,"seconds",60)),time.time(),job["id"]))
                    return True
                if isinstance(exc, VideoReviewRequired):
                    status = "review"
                elif stage=="publishing":
                    status = "review"
                elif job["kind"]=="publish" and isinstance(exc,ValueError):
                    status = "failed"
                else:
                    status = "retry" if job["tries"]<3 else "failed"
                delay=min(3600,30*2**min(7,job["tries"]-1))
                if isinstance(exc,RateLimited):
                    delay=max(delay,exc.seconds)
                db.execute("UPDATE ops_jobs SET status=?,error=?,due=?,updated=? WHERE id=?",
                           (status,str(exc) if (job["kind"]=="publish" and type(exc) is ValueError) or (job["kind"] in ("episode","studio") and type(exc) is VideoReviewRequired) else type(exc).__name__,
                            time.time()+delay,time.time(),job["id"]))
            logger.warning("Job %s %s (%s)",job["id"],status,type(exc).__name__)
        else:
            with self.db() as db:
                db.execute("UPDATE ops_jobs SET status='done',result=?,updated=? WHERE id=? AND status!='cancelled'",
                           (str(result),time.time(),job["id"]))
        finally:
            active_job.reset(marker)
        return True

    def execute(self, job):
        from config.settings import live_settings
        from database.db import VideoBrainDB
        from modules.video_providers import VideoBrain
        from modules.script_generator import ScriptGenerator
        from modules.weekly_report import WeeklyReportEngine
        from main_pipeline import run_from_script
        cfg = live_settings()
        if cfg.db_path.resolve() != self.path.resolve():
            raise RuntimeError("Restart worker after DB_PATH changes")
        cfg.dry_run = bool(job["dry"]) or cfg.dry_run
        if job["kind"] == "episode":
            from modules.studio_plans import Plans, PlanPaused
            try:
                return Plans(cfg).produce(job)
            except PlanPaused:
                with self.db() as db:
                    db.execute("UPDATE ops_jobs SET status='cancelled' WHERE id=?", (job["id"],))
                    db.execute("UPDATE studio_slots SET state='PAUSED' WHERE job=?", (job["id"],))
                return "Paused"
        if job["kind"] == "studio":
            return self.run_studio(cfg, job)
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
            opts = db.execute("SELECT payload FROM video_steps WHERE job=? AND step='options'",(job["id"],)).fetchone()
        if opts:
            from dataclasses import replace
            cfg = replace(cfg,**json.loads(opts[0]))
        if research:
            from dataclasses import replace
            cfg = replace(cfg,dry_run=True,video_profile=research["profile"],trend_region=research["region"],
                          content_language=research["language"],channel_niche=job["topic"])
        if resume:
            stored = json.loads(resume["script"])
            trace = stored.pop("_skills",[])
            script = GeneratedScript.model_validate(stored)
            script._skills = trace
            folder = resume["folder"]
        else:
            brain = VideoBrain(cfg)
            if not job["topic"]:
                from modules.topic_hunter import TopicHunter
                job["topic"] = TopicHunter(cfg,VideoBrainDB(self.path),brain).hunt_daily_topic(job["format"]).selected_topic
                with self.db() as db:
                    db.execute("UPDATE ops_jobs SET topic=? WHERE id=?",(job["topic"],job["id"]))
            script = ScriptGenerator(cfg, VideoBrainDB(self.path),brain).generate(
                topic=job["topic"],video_format=job["format"])
            if job["kind"] == "script":
                return script.model_dump_json()
            folder = "job_"+str(job["id"])+"_"+uuid.uuid4().hex[:12]
            with self.db() as db:
                document = json.loads(script.model_dump_json())
                if isinstance(script._skills,list):
                    document["_skills"]=script._skills
                db.execute("INSERT INTO video_resume VALUES(?,?,?)",(job["id"],json.dumps(document,ensure_ascii=False),folder))
        from modules.video_providers import event
        event("video","resuming scenes" if resume else "rendering")
        out = run_from_script(script,job["topic"],cfg,resume_dir=cfg.output_dir/folder,
            before_publish=lambda video: self.publishing(job["id"],video) if not cfg.dry_run else None)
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
        return json.dumps({"file":out["video_path"],"platforms":sorted(delivered),"quality":out.get("quality_score"),
                           "review":out.get("review",[]),"duration":out.get("duration_sec")},ensure_ascii=False)

    def snapshots(self):
        return sorted(self.folder.glob("snapshot-*.sqlite"),reverse=True)

    def latest_verified(self):
        return next((p for p in self.snapshots() if verified(p)),None)

    def backup(self):
        if self.folder.is_symlink():
            raise RuntimeError("Refusing a linked backup directory")
        self.folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.folder.chmod(0o700)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        target = self.folder / f"snapshot-{stamp}.sqlite"
        fd, name = tempfile.mkstemp(dir=self.folder)
        os.close(fd)
        try:
            dest = sqlite3.connect(name)
            try:
                with self.db() as source:
                    source.backup(dest,pages=256)
                dest.execute("PRAGMA journal_mode=DELETE")
            finally:
                dest.close()
            if not verified(Path(name)):
                raise RuntimeError("Snapshot verification failed")
            os.replace(name,target)
            for old in [p for p in self.snapshots() if verified(p)][7:]:
                old.unlink(missing_ok=True)
            self.state("backup_error","")
            return target
        finally:
            Path(name).unlink(missing_ok=True)

    def daily_backup(self):
        latest = self.latest_verified()
        if not latest or not 0 <= time.time()-latest.stat().st_mtime < 86400:
            self.backup()

    def health(self):
        with self.db() as db:
            status = dict(db.execute("SELECT key,value FROM ops_state"))
            queue = dict(db.execute("SELECT status,count(*) FROM ops_jobs GROUP BY status"))
        latest = self.latest_verified()
        last = latest.stat().st_mtime if latest else 0
        return {"database":"ok","worker":time.time()-float(status.get("heartbeat",0))<30,
                "ffmpeg":bool(resolve_ffmpeg()),"disk_free_gb":round(shutil.disk_usage(self.path.parent).free/1e9,2),
                "last_backup":last,"backup_error":status.get("backup_error",""),"queue":queue}

    def check_incidents(self, checks):
        """Persist one alert per unhealthy interval across restarts and multiple monitors."""
        from modules.proactive_engine import ProactiveEngine
        engine = ProactiveEngine(self.cfg)
        for name, problem in checks.items():
            key = "incident:" + name
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT value FROM ops_state WHERE key=?", (key,)).fetchone()
                if not problem:
                    if row:
                        db.execute("DELETE FROM ops_state WHERE key=?", (key,))
                        db.execute("UPDATE proactive_alerts SET acknowledged=1 WHERE alert_key=?", (row[0],))
                    continue
                alert_key = row[0] if row else key + ":" + uuid.uuid4().hex
                if not row:
                    db.execute("INSERT INTO ops_state VALUES(?,?)", (key, alert_key))
            engine.create_alert(alert_key, "system", "System health · " + name, problem,
                                severity="high", notify_telegram=os.getenv("HEALTH_TELEGRAM","").lower()=="true")

    def monitor_services(self):
        import requests
        try:
            port = int(os.getenv("API_PORT", "8008"))
            response = requests.get(f"http://127.0.0.1:{port}/health", timeout=3, allow_redirects=False)
            online = response.status_code == 200 and response.json().get("service") == "edge-growth-unified-api"
        except (ValueError, requests.RequestException, AttributeError):
            online = False
        h = self.health()
        with self.db() as db:
            stalled = db.execute("""SELECT count(*) FROM ops_jobs WHERE status IN ('running','publishing')
                                    AND updated<?""", (time.time()-7200,)).fetchone()[0]
        self.check_incidents({
            "API": None if online else "Local API health probe failed",
            "Disk": "Less than 2 GB free" if h["disk_free_gb"] < 2 else None,
            "FFmpeg": None if h["ffmpeg"] else "Renderer unavailable",
            "Backup": "Check daily snapshots" if h["backup_error"] or time.time()-h["last_backup"] > 90000 else None,
            "Queue": "No progress for over two hours. Inspect before retrying." if stalled else None,
        })

    def set_price(self, model, incoming, outgoing):
        import math
        if not model.strip() or not all(math.isfinite(n) and n>=0 for n in (incoming,outgoing)):
            raise ValueError("Invalid price")
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO ops_prices VALUES(?,?,?)",(model.strip(),incoming,outgoing))

    def record(self, model, operation, incoming, outgoing, failed, reason=""):
        with self.db() as db:
            rate = db.execute("SELECT input_rate,output_rate FROM ops_prices WHERE model=?",(model,)).fetchone()
            usd = None
            if rate and incoming is not None and outgoing is not None:
                usd = (rate[0]*incoming + rate[1]*outgoing)/1_000_000
            cursor = db.execute("INSERT INTO ops_usage(at,model,operation,input_tokens,output_tokens,usd,failed) VALUES(?,?,?,?,?,?,?)",
                       (time.time(),model,operation,incoming,outgoing,usd,int(failed)))

            if reason:
                db.execute("INSERT INTO ops_call_outcome VALUES(?,?)",(cursor.lastrowid,reason))

    def outcomes(self, days=30):
        with self.db() as db:
            return [dict(row) for row in db.execute("""
                SELECT model, operation, COALESCE(reason,'legacy_unknown') AS cause,
                       COUNT(*) AS calls, MAX(at) AS last_seen
                FROM ops_usage LEFT JOIN ops_call_outcome ON usage_id=ops_usage.id
                WHERE at>=? AND (failed OR reason IS NOT NULL)
                GROUP BY model,operation,cause ORDER BY last_seen DESC""",(time.time()-days*86400,))]

    def usage(self, days=30):
        with self.db() as db:
            return [dict(r) for r in db.execute("""SELECT model,operation,count(*) calls,sum(failed) failures,
                sum(input_tokens) input_tokens,sum(output_tokens) output_tokens,sum(usd) estimated_usd,
                count(*)-count(usd) unpriced FROM ops_usage WHERE at>=? GROUP BY model,operation""",
                (time.time()-days*86400,))]
