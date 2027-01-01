"""Inspect local renders and index evidence. No external copyright lookup."""
import hashlib
import io
import json
import math
import re
import shutil
import subprocess
import time
import uuid
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageFilter, ImageStat

from database.db import VideoBrainDB
from modules.output_media import output_video
from src.ffmpeg_tools import resolve_ffmpeg


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def inspect_video(path):
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg or not shutil.which("ffprobe"):
        raise RuntimeError("Install FFmpeg and ffprobe to inspect videos.")
    raw = subprocess.run(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(path)],
                         capture_output=True,check=True,timeout=25)
    meta = json.loads(raw.stdout)
    video = next((s for s in meta["streams"] if s["codec_type"]=="video" and not s.get("disposition",{}).get("attached_pic")),None)
    audio = next((s for s in meta["streams"] if s["codec_type"]=="audio"),None)
    duration = float(meta["format"].get("duration",0))
    if not video or not math.isfinite(duration) or duration <= 0:
        raise ValueError("Unreadable video or missing duration")
    width,height = video["width"],video["height"]
    fps = float(Fraction(video.get("avg_frame_rate","0/1").replace("0/0","0/1")))
    issues, blockers = [],[]
    score = 100
    if min(width,height)<720:
        score -= 20
        issues.append("Below 720p")
    elif min(width,height)<1080:
        score -= 7
        issues.append("Below 1080p")
    if fps < 23:
        issues.append("Low frame rate")
        score -= 10
    if abs(max(width,height)/min(width,height)-16/9) > .05:
        issues.append("Outside 16:9 or 9:16")
        score -= 5
    if audio:
        delta = abs(float(video.get("duration") or duration)-float(audio.get("duration") or duration))
        if delta > .4:
            blockers.append(f"Audio and video durations differ by {delta:.2f}s")
            score -= 20
    volume = None
    if audio:
        check = subprocess.run([ffmpeg,"-nostdin","-hide_banner","-i",str(path),"-map","0:a:0",
                                "-af","silencedetect=noise=-50dB:d=4,volumedetect","-f","null","-"],capture_output=True,text=True,timeout=max(60,duration/3),check=True)
        result = re.search(r"mean_volume: ([-.0-9]+) dB",check.stderr)
        if "silence_start:" in check.stderr:
            issues.append("Speech gap of at least 4 seconds. Check narration.")
        if "max_volume: 0.0 dB" in check.stderr:
            issues.append("Audio peaks at full scale")
        if result:
            volume = float(result[1])
    if volume is None or volume < -60:
        score -= 35
        blockers.append("Missing, silent or unreadable audio track")
    elif volume < -35 or volume > -6:
        issues.append("Check audio level")
        score -= 10
    samples = []
    for position in (.10,.28,.48,.65,.86):
        frame = subprocess.run([ffmpeg,"-nostdin","-v","error","-ss",str(duration*position),"-i",str(path),
            "-frames:v","1","-vf","scale=1280:1280:force_original_aspect_ratio=decrease",
            "-c:v","mjpeg","-q:v","2","-f","image2pipe","pipe:1"],capture_output=True,timeout=25,check=True)
        if not frame.stdout:
            continue
        with Image.open(io.BytesIO(frame.stdout)) as image:
            gray = image.convert("L").resize((160,90))
            stats = ImageStat.Stat(gray)
            light = stats.mean[0]
            contrast = stats.stddev[0]
            detail = ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES).crop((2,2,158,88))).mean[0]
            tiny = gray.resize((9,8)).tobytes()
            bits = sum(int(tiny[i]>tiny[i+1])<<n for n,i in enumerate(i for i in range(72) if i%9!=8))
            histogram = gray.histogram()
            flat = max(sum(histogram[i:i+6]) for i in range(251))/(160*90)
            rank = contrast + min(40,detail) - abs(light-128)*.38 - flat*100
            samples.append((rank,frame.stdout,bits,contrast,light,position,flat))
    if not samples:
        raise ValueError("No decodable frames")
    if len(samples)<4:
        blockers.append("Too few readable frames")
        score -= 30
    if sum(s[3]<9 or s[4]<12 or s[4]>245 for s in samples)>=3:
        blockers.append("Most sampled frames are blank or poorly exposed")
        score -= 35
    if len({s[2] for s in samples})<=1:
        score -= 15
        issues.append("Sampled frames appear static")
    if sum(s[6]>.50 for s in samples)>=3:
        score -= 20
        issues.append("Large uniform areas in most frames. Check framing and background.")
    elif any(s[6]>.5 for s in samples):
        score -= 5
        issues.append("Some frames have large uniform areas")
    best = max(samples,key=lambda item:item[0])
    alternatives = [s for s in samples if abs(s[5]-best[5])>.15 and s[3]>=9 and 12<s[4]<245
                    and (s[2]^best[2]).bit_count()>=4]
    alternate = max(alternatives,key=lambda s:s[0]+(s[2]^best[2]).bit_count()*.6,default=None)
    return {"version":5, "_alternate":alternate[1] if alternate else None,
            "alternate_second":round(alternate[5]*duration,2) if alternate else None,"width":width,"height":height,"fps":round(fps,2),"seconds":round(duration,2),
            "audio_db":volume,"score":max(0,score),"warnings":issues,"blockers":blockers,
            "cover_second":round(best[5]*duration,2),"frames":[s[2] for s in samples]},best[1]


def similar(left,right):
    if abs(left["seconds"]-right["seconds"])>max(.5,left["seconds"]*.04):
        return False
    a,b = left["frames"],right["frames"]
    return len(a)==len(b)==5 and sum((i^j).bit_count()<=7 for i,j in zip(a,b))>=4


class VideoLibrary:
    def __init__(self,cfg):
        self.cfg = cfg
        self.db = VideoBrainDB(cfg.db_path)
        self.covers = cfg.output_dir / ".covers"
        with self.db.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS video_assets(
              path TEXT PRIMARY KEY,sha TEXT,report TEXT,sources TEXT,scanned REAL);
            CREATE INDEX IF NOT EXISTS asset_hash ON video_assets(sha);
            CREATE TABLE IF NOT EXISTS restricted_sources(source TEXT PRIMARY KEY,reason TEXT);
            CREATE TABLE IF NOT EXISTS video_rights(sha TEXT PRIMARY KEY,evidence TEXT,checked REAL);
            CREATE TABLE IF NOT EXISTS thumbnail_trials(
              sha TEXT PRIMARY KEY, selected TEXT, impressions_a INTEGER, clicks_a INTEGER,
              impressions_b INTEGER, clicks_b INTEGER);
            CREATE TABLE IF NOT EXISTS video_deliveries(
              video_id INTEGER PRIMARY KEY,account TEXT,target TEXT,sha TEXT);
            """)

    def cover(self,sha,variant=None):
        if variant is None:
            variant = self.trial(sha)["selected"]
        return self.covers / (sha + ("-b.jpg" if variant=="B" else ".jpg"))

    def trial(self,sha):
        with self.db.connect() as db:
            row = db.execute("SELECT * FROM thumbnail_trials WHERE sha=?", (sha,)).fetchone()
        return dict(row) if row else dict(selected="A",impressions_a=0,clicks_a=0,impressions_b=0,clicks_b=0)

    def save_trial(self,sha,selected,views_a,clicks_a,views_b,clicks_b):
        if not re.fullmatch("[a-f0-9]{64}",sha) or selected not in ("A","B") or not self.cover(sha,selected).is_file():
            raise ValueError("Thumbnail unavailable")
        if not (0 <= clicks_a <= views_a and 0 <= clicks_b <= views_b):
            raise ValueError("Clicks cannot exceed impressions.")
        with self.db.connect() as db:
            db.execute("INSERT OR REPLACE INTO thumbnail_trials VALUES(?,?,?,?,?,?)",
                       (sha,selected,views_a,clicks_a,views_b,clicks_b))

    def scan(self,path,sources=None):
        path = Path(path)
        relative = output_video(self.cfg.output_dir,path).as_posix()
        sha = digest(path)
        with self.db.connect() as db:
            old = db.execute("SELECT * FROM video_assets WHERE sha=? ORDER BY scanned DESC LIMIT 1",(sha,)).fetchone()
        previous = json.loads(old["report"]) if old else {}
        if (previous.get("version")==5 and self.cover(sha,"A").is_file()
                and (previous.get("alternate_second") is None or self.cover(sha,"B").is_file())):
            report = previous
        else:
            report,jpeg = inspect_video(path)
            self.covers.mkdir(parents=True,exist_ok=True)
            for variant, data in (("A",jpeg),("B",report.pop("_alternate",None))):
                if data:
                    tmp = self.covers / (uuid.uuid4().hex+".tmp")
                    tmp.write_bytes(data)
                    tmp.replace(self.cover(sha,variant))
        if sources is None:
            sources = json.loads(old["sources"]) if old else {"origin":"unverified import"}
        with self.db.connect() as db:
            db.execute("INSERT OR REPLACE INTO video_assets VALUES(?,?,?,?,?)",
                       (relative,sha,json.dumps(report),json.dumps(sources),time.time()))
        return self.details(relative)

    def details(self,relative):
        with self.db.connect() as db:
            row = db.execute("""SELECT a.*,r.evidence FROM video_assets a LEFT JOIN video_rights r ON a.sha=r.sha
                                WHERE path=?""",(relative,)).fetchone()
            if not row:
                return None
            report = json.loads(row["report"])
            exact,near = [],[]
            for other in db.execute("SELECT path,sha,report FROM video_assets WHERE path!=?",(relative,)):
                if row["sha"]==other["sha"]:
                    exact.append(other["path"])
                elif similar(report,json.loads(other["report"])):
                    near.append(other["path"])
            sources = json.loads(row["sources"])
            from modules.studio_tools import rights_flags, repeated
            flags = rights_flags(sources.get("stock",[]))
            report["warnings"].extend(flags)
            if flags and not row["evidence"]:
                report["blockers"].append("Document stock media rights before delivery")
            identifiers = self.identifiers(row["sha"],sources)
            clip_ids = [clip["id"] for clip in sources.get("stock",[])]
            if len(clip_ids) != len(set(clip_ids)):
                report["warnings"].append("Repeated stock footage in this video")
            reused = []
            if clip_ids:
                for asset in db.execute("SELECT path,sources FROM video_assets WHERE sha<>?",(row["sha"],)):
                    other_clips = json.loads(asset["sources"]).get("stock",[])
                    overlap = set(clip_ids).intersection(c["id"] for c in other_clips)
                    prints = [c["frames"] for c in other_clips if c.get("frames")]
                    if prints:
                        overlap.update(c["id"] for c in sources["stock"] if repeated(c.get("frames"),prints))
                    if overlap:
                        reused.append({"path":asset["path"],"clips":sorted(overlap)})
            for item in db.execute("SELECT source,reason FROM restricted_sources"):
                if item["source"] in identifiers:
                    report["blockers"].append("Restricted source "+item["source"]+" · "+item["reason"])
            if sources.get("missing_visuals"):
                report["blockers"].append("Missing visual footage")
            published = [dict(r) for r in db.execute("""SELECT v.platform,v.platform_video_id,d.target
                FROM videos v LEFT JOIN video_deliveries d ON v.id=d.video_id
                WHERE v.platform IN ('youtube','facebook') AND (d.sha=? OR v.file_path=?)""",
                (row["sha"],str(self.cfg.output_dir/relative)))]
        return dict(report,path=relative,sha=row["sha"],sources=sources,reused=reused,
                    evidence=row["evidence"],exact=exact,near=near,published=published)

    @staticmethod
    def identifiers(sha,sources):
        ids = ["video:"+sha]
        if sources.get("parent"):
            ids.append("video:"+sources["parent"])
        if sources.get("music_sha"):
            ids.append("music:"+sources["music_sha"])
        ids.extend(clip["id"] for clip in sources.get("stock",[]))
        return ids

    def restrict(self,source,reason):
        with self.db.connect() as db:
            if reason.strip():
                db.execute("INSERT OR REPLACE INTO restricted_sources VALUES(?,?)",(source,reason.strip()))
            else:
                db.execute("DELETE FROM restricted_sources WHERE source=?",(source,))

    def rights(self,sha,note):
        with self.db.connect() as db:
            if note.strip():
                db.execute("INSERT OR REPLACE INTO video_rights VALUES(?,?,?)",(sha,note.strip(),time.time()))
            else:
                db.execute("DELETE FROM video_rights WHERE sha=?",(sha,))

    def delivery(self,video_id,account,target,sha):
        with self.db.connect() as db:
            db.execute("INSERT INTO video_deliveries VALUES(?,?,?,?)",(video_id,account,target,sha))


def retention(db,fmt):
    with db.connect() as conn:
        rows = conn.execute("""SELECT v.hook_text,s.retention_percent,s.views FROM videos v
            JOIN analytics_snapshots s ON s.id=(SELECT id FROM analytics_snapshots
            WHERE video_id=v.id ORDER BY recorded_at DESC,id DESC LIMIT 1)
            WHERE v.format=? AND v.platform IN ('youtube','facebook') AND s.views>=10
            AND s.retention_percent>0 ORDER BY v.published_at DESC LIMIT 30""",(fmt,)).fetchall()
    if not rows:
        return None
    avg = sum(r["retention_percent"]*r["views"] for r in rows)/sum(r["views"] for r in rows)
    best = max(rows,key=lambda r:r["retention_percent"])
    advice = ("Lead with the payoff immediately. Remove preambles and shorten transitions." if avg<45
              else "Maintain the opening pace. Add a fresh example before the midpoint.")
    return {"videos":len(rows),"percent":round(avg,1),"best_hook":best["hook_text"][:180],"advice":advice}


def retention_estimate(db, info):
    """Estimate from similar-length historical uploads, using one latest sample per upload."""
    fmt = "short" if info["height"]>info["width"] else "long"
    with db.connect() as conn:
        rows = conn.execute("""SELECT s.retention_percent, s.avg_view_duration_sec FROM videos v
            JOIN analytics_snapshots s ON s.id=(SELECT id FROM analytics_snapshots
            WHERE video_id=v.id ORDER BY recorded_at DESC,id DESC LIMIT 1)
            WHERE v.format=? AND v.platform IN ('youtube','facebook') AND s.views>=10
            AND s.retention_percent>0 AND s.avg_view_duration_sec>0
            ORDER BY v.published_at DESC LIMIT 100""",(fmt,)).fetchall()
    # Infer historical duration from watch time and percentage viewed.
    values = sorted(p for p,avg in rows if .7*info["seconds"] <= 100*avg/p <= 1.3*info["seconds"])
    if len(values)<5:
        return None
    from statistics import median, quantiles
    low, _, high = quantiles(values, n=4, method="inclusive")
    return {"videos":len(values),"median":round(median(values),1),"low":round(low,1),"high":round(high,1)}
