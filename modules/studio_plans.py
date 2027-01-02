"""Durable channel schedules. No network calls or recurring work on import."""
from dataclasses import dataclass, asdict, replace
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import logging
import time
import unicodedata

from apscheduler.triggers.cron import CronTrigger
from modules.operations import Ops, VideoReviewRequired
from modules.video_checks import digest, inspect_video, similar

log = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_plans(
 target TEXT PRIMARY KEY, config TEXT NOT NULL, revised REAL NOT NULL);
CREATE TABLE IF NOT EXISTS studio_slots(
 job INTEGER PRIMARY KEY REFERENCES ops_jobs(id),target TEXT, kind TEXT, due INTEGER,
 day TEXT, revision REAL, project TEXT DEFAULT '', topic TEXT DEFAULT '',
 file TEXT, sha TEXT, info TEXT, state TEXT DEFAULT 'QUEUED', remote TEXT,
 last_poll REAL DEFAULT 0, metrics TEXT, UNIQUE(target,kind,due), UNIQUE(target,sha));
CREATE TRIGGER IF NOT EXISTS report_release AFTER UPDATE OF state ON studio_slots
 WHEN OLD.state!=NEW.state AND NEW.state IN ('UPLOADING','VERIFYING','REVIEW','PUBLISHED','PAUSED') BEGIN
 INSERT INTO task_events(job,kind,detail) VALUES(NEW.job,'release',NEW.state);
END;
CREATE INDEX IF NOT EXISTS slots_due ON studio_slots(state,due);
CREATE TABLE IF NOT EXISTS release_attempts(
 job INTEGER PRIMARY KEY,target TEXT,started REAL);
CREATE TABLE IF NOT EXISTS channel_focus(target TEXT PRIMARY KEY, options TEXT, niche TEXT);
CREATE TABLE IF NOT EXISTS episode_research(job INTEGER PRIMARY KEY, details TEXT);
CREATE TABLE IF NOT EXISTS studio_topics(
 target TEXT, topic TEXT, job INTEGER UNIQUE, PRIMARY KEY(target,topic));
CREATE TABLE IF NOT EXISTS studio_catalog(
 project TEXT PRIMARY KEY, folder TEXT, channel TEXT, niche TEXT, seo TEXT, report TEXT, created REAL,
 archived INTEGER DEFAULT 0);
"""

@dataclass(frozen=True)
class Plan:
    target: str
    channel: str
    niche: str
    approved_urls: str = ""
    provider: str = "gemini"
    ai_calls: int = 0
    zone: str = "Asia/Dhaka"
    long: str = "0 18 * * *"
    short: str = ""
    language: str = "Bangla"
    countries: str = "BD"
    audience: str = "General"
    style: str = "Documentary"
    voice: str = "bn-BD-NabanitaNeural"
    playlist: str = ""
    evidence: str = ""
    lead: int = 120
    reserve: int = 0
    daily: int = 2
    minimum: int = 60
    maximum: int = 600
    threshold: int = 90
    enabled: bool = False
    publish: bool = False
    kids: bool = False
    synthetic: bool = True

    short_seconds: int = 45

    def niches(self):
        return list(dict.fromkeys(n.strip() for n in self.niche.splitlines() if n.strip()))

    def approved(self, manifest):
        allowed = set(self.approved_urls.split())
        return bool(manifest) and all(
            item.get("status") == "downloaded" and item.get("license") and
            item.get("provider") in {"pexels_video","pixabay_video"} and
            item.get("source_url") in allowed and not item.get("attribution_required")
            for item in manifest)

    def validate(self):
        if not 10 <= self.short_seconds <= 180 or len(self.niches()) > 5:
            raise ValueError("Choose 10–180 seconds and up to five niche options")
        if self.enabled and self.publish and not self.approved_urls.strip():
            raise ValueError("List the exact stock asset URLs cleared for this channel")
        bangla = self.language.lower() in ("bangla","bn","bengali","বাংলা")
        if bangla and self.enabled and self.voice not in ("bn-BD-NabanitaNeural","bn-BD-PradeepNeural"):
            raise ValueError("Use bn-BD-NabanitaNeural or bn-BD-PradeepNeural")
        if self.ai_calls and self.ai_calls < 1+int(bangla)+int(bool(self.publish or self.evidence)):
            raise ValueError("Insufficient AI request budget")
        if not all(x.strip() for x in (self.target,self.channel,self.niche,self.long or self.short)):
            raise ValueError("Channel, niche and at least one schedule required")
        if not (1 <= self.daily <= 30 and 0 <= self.reserve <= 5 and 1 <= self.lead <= 1440
                and 0 <= self.minimum <= self.maximum <= 3600 and 90 <= self.threshold <= 100):
            raise ValueError("Check daily limit, reserve, lead, duration or quality threshold")
        try:
            for expr in (self.long,self.short):
                if expr:
                    CronTrigger.from_crontab(expr,timezone=ZoneInfo(self.zone))
        except (KeyError,ValueError) as exc:
            raise ValueError("Invalid five-field cron or IANA timezone") from exc
        if self.enabled and self.publish and not self.evidence.strip():
            raise ValueError("Add trusted reference material for factual checks before enabling publishing")

    def slots(self, start, now):
        zone = ZoneInfo(self.zone)
        eligible = []
        for kind,expr in (("long",self.long),("short",self.short)):
            if not expr:
                continue
            trigger = CronTrigger.from_crontab(expr,timezone=zone)
            after = datetime.fromtimestamp(start,zone)
            extra = 0
            for _ in range(1500):
                stamp = trigger.get_next_fire_time(None,after)
                if not stamp:
                    break
                due = int(stamp.timestamp())
                if due > now+self.lead*60:
                    extra += 1
                    if extra > self.reserve:
                        break
                eligible.append((due,kind,stamp.date().isoformat()))
                after = datetime.fromtimestamp(due+1,zone)
        return sorted(eligible)

def normal(text):
    return " ".join(unicodedata.normalize("NFKC",text).casefold().split())

def choose(candidates, history):
    for candidate in candidates:
        key = normal(candidate["topic"])
        if key and all(SequenceMatcher(None,key,old,autojunk=False).ratio()<.86 for old in history):
            return candidate
    raise VideoReviewRequired("No fresh topic in research feed")

class Plans:
    def __init__(self,cfg):
        self.cfg = cfg
        self.ops = Ops(cfg)
        with self.ops.db() as db:
            db.executescript(SCHEMA)

    def list(self):
        with self.ops.db() as db:
            return [(Plan(**json.loads(row["config"])),row["revised"]) for row in db.execute("SELECT * FROM studio_plans")]

    def save(self,plan,now=None):
        plan.validate()
        if plan.enabled and plan.publish and (plan.target != self.cfg.youtube_channel_id or not self.cfg.youtube_token_file.is_file()):
            raise ValueError("Connect OAuth for the selected YouTube channel first")
        now = time.time() if now is None else now
        with self.ops.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR REPLACE INTO studio_plans VALUES(?,?,?)",
                       (plan.target,json.dumps(asdict(plan),ensure_ascii=False),now))
            db.execute("""UPDATE ops_jobs SET status='cancelled' WHERE status IN ('queued','retry')
                        AND id IN (SELECT job FROM studio_slots WHERE target=?)""",(plan.target,))
            db.execute("""UPDATE studio_slots SET state='PAUSED' WHERE target=?
                       AND state IN ('QUEUED','READY')""",(plan.target,))

    def halt(self,enabled):
        self.ops.state("studio_halt",int(enabled))
        if not enabled:
            with self.ops.db() as db:
                db.execute("UPDATE ops_state SET value=? WHERE key LIKE 'studio_cursor:%'",(str(time.time()),))
                db.execute("""UPDATE ops_jobs SET status='retry', due=? WHERE status='cancelled' AND id IN
                    (SELECT job FROM studio_slots s JOIN studio_plans p USING(target)
                     WHERE s.revision=p.revised AND state='PAUSED' AND due>=? AND remote IS NULL)""",
                    (time.time(),time.time()-900))

    def stopped(self,db):
        return bool(db.execute("SELECT 1 FROM ops_state WHERE key='studio_halt' AND value='1'").fetchone())

    def tick(self, now=None):
        now = time.time() if now is None else now
        total = 0
        for plan,revision in self.list():
            if not plan.enabled:
                continue
            cursor_key = f"studio_cursor:{plan.target}"
            with self.ops.db() as db:
                cursor = db.execute("SELECT value FROM ops_state WHERE key=?",(cursor_key,)).fetchone()
            start = max(revision,min(now,float(cursor[0])) if cursor else revision)
            # Bound each catch-up pass even for a schedule that fires every minute.
            end = min(now,start+86400)
            candidates = plan.slots(start,end)
            with self.ops.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if self.stopped(db) or not db.execute("SELECT 1 FROM studio_plans WHERE target=? AND revised=?",
                                                       (plan.target,revision)).fetchone():
                    continue
                db.execute("INSERT OR REPLACE INTO ops_state VALUES(?,?)",(cursor_key,str(end)))
                for due,kind,day in candidates:
                    if db.execute("SELECT count(*) FROM studio_slots WHERE target=? AND day=? AND state!='PAUSED'",
                                  (plan.target,day)).fetchone()[0]>=plan.daily:
                        continue
                    old = db.execute("SELECT * FROM studio_slots WHERE target=? AND kind=? AND due=?",
                                     (plan.target,kind,due)).fetchone()
                    if old and (old["state"]!="PAUSED" or old["remote"] or old["revision"]==revision):
                        continue
                    if old:
                        db.execute("DELETE FROM studio_slots WHERE job=?",(old["job"],))
                    dry = self.cfg.dry_run or not plan.publish
                    jid = db.execute("""INSERT INTO ops_jobs(kind,topic,format,dry,status,due,updated)
                        VALUES('episode',?,?,?,'queued',?,?)""",(plan.niche,kind,int(dry),now,now)).lastrowid
                    db.execute("INSERT INTO studio_slots(job,target,kind,due,day,revision) VALUES(?,?,?,?,?,?)",
                               (jid,plan.target,kind,due,day,revision))
                    db.execute("INSERT INTO studio_queue VALUES(?,?,?,?)",(jid,json.dumps({"channel_name":plan.channel}),"QUEUED",""))
                    total += 1
        return total

    def current(self,db,job):
        row = db.execute("""SELECT s.*,p.config,p.revised,j.dry,j.status FROM studio_slots s
            JOIN studio_plans p USING(target) JOIN ops_jobs j ON j.id=s.job WHERE job=?""",(job,)).fetchone()
        if not row or row["revision"]!=row["revised"] or self.stopped(db):
            raise PlanPaused()
        plan = Plan(**json.loads(row["config"]))
        if not plan.enabled or row["status"]=="cancelled":
            raise PlanPaused()
        return plan,dict(row)

    def feedback(self, target, kind):
        # Only compare like-for-like checkpoints and formats on this channel.
        with self.ops.db() as db:
            return [dict(r) for r in db.execute("""SELECT s.topic,a.views,a.likes,a.comments
                FROM studio_slots s JOIN yt_studio_analytics a ON s.project=a.project_id
                WHERE s.target=? AND s.kind=? AND s.state='PUBLISHED' AND a.checkpoint_label='24h'
                ORDER BY a.views DESC LIMIT 5""",(target,kind))]

    def research(self, job, plan, row):
        from modules.channel_trends import discover, WaitingForTrends
        with self.ops.db() as db:
            cached = db.execute("SELECT details FROM episode_research WHERE job=?",(job,)).fetchone()
            if cached and row["topic"]:
                return json.loads(cached[0])["selected"]
            locked = db.execute("SELECT niche FROM channel_focus WHERE target=? AND options=?",
                                (plan.target,plan.niche)).fetchone()
        choices = []
        report = dict(checked=time.time(),format=row["kind"],feeds={})
        for option in ([locked[0]] if locked else plan.niches()):
            candidates,health = discover(self.cfg,option,plan,row["kind"])
            report["feeds"][option] = health
            choices.extend(candidates)
        choices.sort(key=lambda c:-c["opportunity_score"])
        with self.ops.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self.current(db,job)
            previous = [r[0] for r in db.execute("SELECT topic FROM studio_topics WHERE target=? AND job!=?",
                                                  (plan.target,job))]
            try:
                chosen = choose(choices,previous)
            except VideoReviewRequired:
                chosen = None
            if chosen:
                db.execute("INSERT OR REPLACE INTO channel_focus VALUES(?,?,?)",
                           (plan.target,plan.niche,chosen["niche"]))
                db.execute("INSERT INTO studio_topics VALUES(?,?,?)",(plan.target,normal(chosen["topic"]),job))
                db.execute("UPDATE studio_slots SET topic=? WHERE job=?",(chosen["topic"],job))
                db.execute("UPDATE ops_jobs SET topic=? WHERE id=?",(chosen["topic"],job))
            report["selected"] = chosen
            db.execute("INSERT OR REPLACE INTO episode_research VALUES(?,?)",(job,json.dumps(report,ensure_ascii=False)))
            db.execute("INSERT INTO task_events(job,kind,detail) VALUES(?, 'research', ?)",
                       (job,chosen["niche"]+" · "+chosen["topic"] if chosen else "Waiting for fresh matching sources"))
        if not chosen:
            raise WaitingForTrends()
        return chosen

    def reserve_ai(self, jid, limit):
        key = f"studio_requests:{jid}"
        with self.ops.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self.current(db,jid)
            if limit == 0:
                return
            db.execute("INSERT OR IGNORE INTO ops_state VALUES(?, '0')",(key,))
            if not db.execute("UPDATE ops_state SET value=value+1 WHERE key=? AND CAST(value AS INTEGER)<?",
                              (key,limit)).rowcount:
                raise VideoReviewRequired("AI request budget reached")

    @staticmethod
    def attachments(folder, kind):
        names = ["13-SEO-Metadata/seo_metadata.json"]
        if kind == "long":
            names += ["10-Thumbnails/selected_thumbnail.png","08-Subtitles/subtitles.srt"]
        return {name:digest(folder/name) for name in names}

    def produce(self,job):
        from modules.youtube_studio_engine import AutonomousYouTubeStudio
        jid = job["id"]
        with self.ops.db() as db:
            plan,row = self.current(db,jid)
        def stage(project,name):
            with self.ops.db() as db:
                db.execute("BEGIN IMMEDIATE")
                self.current(db,jid)
                db.execute("UPDATE studio_queue SET stage=?,project=? WHERE job=?",(name,project,jid))
                db.execute("UPDATE studio_slots SET project=?,state=? WHERE job=?",(project,name,jid))
                db.execute("UPDATE ops_jobs SET updated=?,result=? WHERE id=?",(time.time(),project,jid))
        if row["state"] == "READY" and row["sha"] and digest(Path(row["file"])) == row["sha"]:
            with self.ops.db() as db:
                return db.execute("SELECT result FROM ops_jobs WHERE id=?",(jid,)).fetchone()[0]
        if plan.publish and (self.cfg.dry_run or row["dry"] or plan.target != self.cfg.youtube_channel_id
                             or not self.cfg.youtube_token_file.is_file()):
            raise VideoReviewRequired("Live channel unavailable")
        studio = AutonomousYouTubeStudio(replace(self.cfg,dry_run=True,bgm_path=None,ai_primary_provider=plan.provider))
        studio.reserve_ai = lambda: self.reserve_ai(jid, plan.ai_calls)
        studio.resume_id = row["project"]
        studio.short_required = row["kind"]=="short"
        studio.on_stage = stage
        studio.plan = plan
        studio.feedback = self.feedback(plan.target,row["kind"])
        def research_episode():
            stage(row["project"],"RESEARCHING")
            return self.research(jid,plan,row)
        studio.research_episode = research_episode
        report = studio.run_project(topic=row["topic"],channel_name=plan.channel,niche=plan.niche,
                                    language=plan.language,publishing_mode="approval_required")
        project = report["project_id"]
        if report["publishing_status"]!="READY_TO_PUBLISH":
            raise VideoReviewRequired("Check QA report")
        files = report["short_files"] if row["kind"]=="short" else [report["final_video_file"]]
        for file in files:
            path = Path(file)
            info,_ = inspect_video(path)
            info.pop("_alternate",None)
            folder = Path(report["project_dir"])
            checks = folder/"15-Quality-Reports"
            checks.mkdir(exist_ok=True)
            (checks/(path.stem+".technical.json")).write_text(json.dumps(info,indent=2),encoding="utf8")
            if info["blockers"] or info["score"]<plan.threshold:
                continue
            if row["kind"]=="short":
                if info["height"]<=info["width"] or not 3<=info["seconds"]<=180:
                    continue
            elif not plan.minimum<=info["seconds"]<=plan.maximum:
                continue
            sha = digest(path)
            info["attachments"] = self.attachments(Path(report["project_dir"]),row["kind"])
            report["technical_review"] = info
            payload = json.dumps(report,ensure_ascii=False)
            with self.ops.db() as db:
                db.execute("BEGIN IMMEDIATE")
                self.current(db,jid)
                if any(item["sha"]==sha or similar(json.loads(item["info"]),info)
                       for item in db.execute("SELECT sha,info FROM studio_slots WHERE target=? AND info IS NOT NULL AND job!=?",
                                              (plan.target,jid))):
                    continue
                db.execute("UPDATE studio_slots SET state='READY',project=?,file=?,sha=?,info=? WHERE job=?",
                           (project,str(path),sha,json.dumps(info),jid))
                db.execute("UPDATE ops_jobs SET result=?,updated=?,error='' WHERE id=?",(payload,time.time(),jid))
                db.execute("UPDATE studio_queue SET stage='READY' WHERE job=?",(jid,))
                return payload
        with self.ops.db() as db:
            db.execute("UPDATE yt_studio_projects SET status='BLOCKED' WHERE project_id=?",(project,))
        stage(project,"BLOCKED")
        raise VideoReviewRequired("No eligible distinct video within duration and technical limits")

    def dispatch(self, now=None):
        if self.cfg.dry_run:
            return
        now = time.time() if now is None else now
        with self.ops.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.stopped(db):
                return
            # A worker may have died after YouTube accepted the insert. Never repeat it.
            db.execute("UPDATE studio_slots SET state='REVIEW' WHERE state='UPLOADING' AND last_poll<?",(now-3600,))
            item = db.execute("""SELECT job FROM studio_slots s JOIN ops_jobs j ON j.id=s.job
                JOIN studio_plans p USING(target) WHERE s.revision=p.revised AND j.status='done' AND j.dry=0
                AND ((s.state='READY' AND s.due<=? AND s.last_poll<=?) OR (s.state='VERIFYING' AND s.last_poll<=?))
                ORDER BY s.last_poll,s.due LIMIT 1""",(now,now-60,now-60)).fetchone()
            if not item:
                return
            jid = item[0]
            plan,row = self.current(db,jid)
            if (not plan.publish or plan.target!=self.cfg.youtube_channel_id or
                not self.cfg.youtube_token_file.is_file()):
                db.execute("UPDATE studio_slots SET state='REVIEW' WHERE job=?",(jid,))
                return
            if not row["remote"]:
                today = datetime.fromtimestamp(now,ZoneInfo(plan.zone)).replace(hour=0,minute=0,second=0,microsecond=0)
                used = db.execute("SELECT count(*) FROM release_attempts WHERE target=? AND started>=?",
                                  (plan.target,today.timestamp())).fetchone()[0]
                if used >= plan.daily:
                    db.execute("UPDATE studio_slots SET last_poll=? WHERE job=?",(now,jid))
                    db.execute("UPDATE ops_jobs SET error='Daily upload limit' WHERE id=?",(jid,))
                    return
            result = json.loads(db.execute("SELECT result FROM ops_jobs WHERE id=?",(jid,)).fetchone()[0])
            db.execute("UPDATE studio_slots SET state=?,last_poll=? WHERE job=?",
                       ("VERIFYING" if row["remote"] else "UPLOADING",now,jid))
        sending = False
        try:
            yt = self.client(plan)
            remote = row["remote"]
            if not remote:
                if (digest(Path(row["file"])) != row["sha"] or
                    self.attachments(Path(result["project_dir"]),row["kind"]) != json.loads(row["info"])["attachments"]):
                    raise VideoReviewRequired("Changed media")
                with self.ops.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    self.current(db,jid)
                    db.execute("INSERT INTO release_attempts VALUES(?,?,?)",(jid,plan.target,now))
                sending = True
                remote = self.upload(yt,plan,row,Path(result["project_dir"]))

            with self.ops.db() as db:
                attempt = db.execute("SELECT started FROM release_attempts WHERE job=?",(jid,)).fetchone()
            started = attempt[0] if attempt else row["due"]
            response = yt.videos().list(part="status,snippet",id=remote).execute()["items"]
            if not response:
                if now-started>86400:
                    raise VideoReviewRequired("No verification response")
                return
            video = response[0]
            status = video["status"]
            if video["id"]!=remote or video["snippet"]["channelId"]!=plan.target or status["uploadStatus"] in (
                    "failed","rejected","deleted"):
                raise VideoReviewRequired("Check YouTube status")
            if status["uploadStatus"]!="processed" or status["privacyStatus"]!="public":
                if now-started>86400:
                    raise VideoReviewRequired("Publication not confirmed")
                return
            url = "https://youtu.be/"+remote
            result.update(publishing_status="PUBLISHED",youtube_video_id=remote,published_url=url,
                          published_at=datetime.fromtimestamp(now,timezone.utc).isoformat(),
                          published_file=row["file"],publishing_mode="fully_autonomous")
            payload = json.dumps(result,ensure_ascii=False,indent=2)
            with self.ops.db() as db:
                db.execute("UPDATE studio_slots SET state='PUBLISHED' WHERE job=?",(jid,))
                db.execute("UPDATE studio_queue SET stage='PUBLISHED' WHERE job=?",(jid,))
                db.execute("UPDATE ops_jobs SET result=?,updated=?,error='' WHERE id=?",(payload,time.time(),jid))
                db.execute("""UPDATE yt_studio_projects SET status='PUBLISHED',youtube_video_id=?,published_url=?,
                    report_json=? WHERE project_id=?""",(remote,url,payload,row["project"]))
            (Path(result["project_dir"])/"16-Publishing-Reports"/"final_production_report.json").write_text(payload,encoding="utf8")
        except Exception as exc:
            with self.ops.db() as db:
                if not sending and not row["remote"] and not isinstance(exc,VideoReviewRequired):
                    db.execute("UPDATE studio_slots SET state='READY' WHERE job=?",(jid,))
                if isinstance(exc,VideoReviewRequired):
                    db.execute("UPDATE studio_slots SET state='REVIEW' WHERE job=? AND state!='PUBLISHED'",(jid,))
                db.execute("UPDATE studio_slots SET state='REVIEW' WHERE job=? AND state='UPLOADING'",(jid,))
                db.execute("UPDATE ops_jobs SET error=? WHERE id=?",(type(exc).__name__,jid))
            log.warning("Studio delivery %s: %s",jid,type(exc).__name__)

    def client(self,plan):
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        creds = Credentials.from_authorized_user_file(str(self.cfg.youtube_token_file))
        yt = build("youtube","v3",credentials=creds)
        if [x["id"] for x in yt.channels().list(part="id",mine=True).execute()["items"]] != [plan.target]:
            raise VideoReviewRequired("Channel mismatch")
        return yt

    def upload(self,yt,plan,row,folder):
        from googleapiclient.http import MediaFileUpload
        seo = json.loads((folder/"13-SEO-Metadata"/"seo_metadata.json").read_text(encoding="utf8"))
        short = row["kind"]=="short"
        body = {"snippet":{"title":seo["primary_title"][:90]+(" #Shorts" if short else ""),
                           "description":(seo["description"]+"\n"+" ".join(seo["hashtags"]))[:5000],
                           "tags":seo["tags"],"categoryId":"22"},
                "status":{"privacyStatus":"public","selfDeclaredMadeForKids":plan.kids,
                          "containsSyntheticMedia":plan.synthetic}}
        media = MediaFileUpload(row["file"],mimetype="video/mp4",resumable=True)
        remote = yt.videos().insert(part="snippet,status",body=body,media_body=media).execute()["id"]
        if not remote:
            raise VideoReviewRequired("Upload unconfirmed")
        with self.ops.db() as db:
            db.execute("UPDATE studio_slots SET remote=?,state='VERIFYING' WHERE job=?",(remote,row["job"]))
        if not short:
            yt.thumbnails().set(videoId=remote,media_body=MediaFileUpload(
                str(folder/"10-Thumbnails"/"selected_thumbnail.png"),mimetype="image/png")).execute()
            yt.captions().insert(part="snippet",body={"snippet":{"videoId":remote,"language":
                "bn" if plan.language.lower() in ("bangla","bn") else "en","name":"Studio"}},
                media_body=MediaFileUpload(str(folder/"08-Subtitles"/"subtitles.srt"),
                                           mimetype="application/octet-stream")).execute()
        if plan.playlist:
            yt.playlistItems().insert(part="snippet",body={"snippet":{"playlistId":plan.playlist,
                "resourceId":{"kind":"youtube#video","videoId":remote}}}).execute()
        return remote

    def rows(self,limit=100):
        with self.ops.db() as db:
            return [dict(r) for r in db.execute("""SELECT s.*,j.status,j.dry,j.error,j.tries FROM studio_slots s
                JOIN ops_jobs j ON j.id=s.job ORDER BY due DESC LIMIT ?""",(limit,))]

class PlanPaused(Exception):
    pass
