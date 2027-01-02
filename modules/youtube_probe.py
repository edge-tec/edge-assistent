"""Explicit, private-only upload test. Never enqueue general publishing or change DRY_RUN."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from googleapiclient.http import MediaFileUpload
from modules.operations import Ops
from src.ffmpeg_tools import resolve_ffmpeg


def save_secret(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as file:
        tmp = Path(file.name)
        file.write(data.encode("utf8") if isinstance(data,str) else data)
    try:
        os.chmod(tmp,0o600)
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def checked_token(creds, expected=""):
    from modules.youtube_connect import _fetch_authenticated_channel_info, _summarize_scopes
    scopes = creds.granted_scopes if creds.granted_scopes is not None else creds.scopes
    if not creds.refresh_token or not _summarize_scopes(scopes)["upload"]:
        raise ValueError("Google did not grant offline upload access")
    info = _fetch_authenticated_channel_info(creds)
    if not info["channel_id"] or (expected and info["channel_id"] != expected):
        raise ValueError("Select the configured YouTube channel")
    return info


def test_clip(dest):
    binary = resolve_ffmpeg()
    if not binary:
        raise RuntimeError("FFmpeg is unavailable")
    subprocess.run([binary,"-nostdin","-loglevel","error","-y","-f","lavfi","-i",
                    "testsrc2=size=1280x720:rate=24","-t","6","-an","-c:v","libx264","-preset","veryfast",
                    "-pix_fmt","yuv420p","-movflags","+faststart",str(dest)],check=True,timeout=60)


def _client(cfg):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(str(cfg.youtube_token_file))
    checked_token(creds,cfg.youtube_channel_id)
    return build("youtube","v3",credentials=creds,cache_discovery=False)


def private_upload_check(cfg):
    """Submit a single generated clip per channel. Subsequent checks read the same ID."""
    target = cfg.youtube_channel_id.strip()
    if not target or not cfg.youtube_token_file.is_file():
        raise ValueError("Connect YouTube first")
    yt = _client(cfg)
    ops = Ops(cfg)
    key = "youtube_private_probe:"+target
    with ops.db() as db:
        record = db.execute("SELECT value FROM ops_state WHERE key=?",(key,)).fetchone()
    if record:
        stored = json.loads(record[0])
        if not stored.get("id"):
            raise RuntimeError("Previous upload unconfirmed. Check YouTube Studio before retrying.")
        video_id = stored["id"]
    else:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"private-test.mp4"
            test_clip(path)
            media = MediaFileUpload(str(path),mimetype="video/mp4",resumable=True)
            request = yt.videos().insert(part="snippet,status",notifySubscribers=False,
                body={"snippet":{"title":"Auto Pilot · Private upload check","description":
                      "Six-second generated test pattern for connection verification.","categoryId":"28"},
                      "status":{"privacyStatus":"private","selfDeclaredMadeForKids":False}},
                media_body=media)
            with ops.db() as db:
                if not db.execute("INSERT OR IGNORE INTO ops_state VALUES(?,?)",
                                  (key,json.dumps({"started":time.time()}))).rowcount:
                    raise RuntimeError("Another upload check is already in progress")
            try:
                video_id = request.execute(num_retries=0)["id"]
                if not video_id:
                    raise ValueError("Missing YouTube ID")
            except Exception:
                ops.activity("YouTube private upload","unconfirmed")
                raise
            finally:
                media.stream().close()
            ops.state(key,json.dumps({"id":video_id}))
            ops.activity("YouTube private upload","pending",file="https://youtu.be/"+video_id)
    items = yt.videos().list(part="snippet,status",id=video_id).execute().get("items",[])
    result = {"id":video_id,"verified":False,"status":"processing"}
    if not items:
        return result
    item = items[0]
    status = item["status"]
    if (item["id"]!=video_id or item["snippet"]["channelId"]!=target or
            status["privacyStatus"]!="private" or status["uploadStatus"] in ("deleted","failed","rejected")):
        ops.activity("YouTube private upload","failed",error="Check channel, visibility or processing")
        raise ValueError("Private upload verification failed")
    if status["uploadStatus"]=="processed":
        result.update(verified=True,status="processed")
        if not record or not stored.get("verified"):
            ops.activity("YouTube private upload","verified",file="https://youtu.be/"+video_id)
            ops.state(key,json.dumps(result))
    return result
