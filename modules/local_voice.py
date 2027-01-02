"""Small, isolated guest command set. Never invokes an agent or opens the owner's DB."""
from datetime import datetime
import os
from pathlib import Path
import re
import subprocess
import atexit
import json
import sys
from threading import Lock, Timer, current_thread
import numpy as np
from modules.speaker_encoder import decode, UnclearVoice

_inference = Lock()


def runtime():
    home = Path.home()
    local = Path(__file__).resolve().parents[1]/".voice-local"
    if not os.getenv("EDGE_STT_PYTHON") and not os.getenv("EDGE_STT_MODEL"):
        if (local/"venv/bin/python").is_file() and (local/"small/model.safetensors").is_file():
            return local/"venv/bin/python", local/"small"
    python = Path(os.getenv("EDGE_STT_PYTHON") or home/"Library/Application Support/FrameX AI/OpenSourceTTS/venv/bin/python")
    cache = home/".cache/huggingface/hub/models--openai--whisper-large-v3-turbo/snapshots"
    model = os.getenv("EDGE_STT_MODEL")
    candidates = [Path(model)] if model else sorted(cache.glob("*"))
    for path in candidates:
        if python.is_file() and (path/"model.safetensors").is_file():
            return python, path
    raise RuntimeError("স্থানীয় Whisper মডেল ও Python সেট করুন (EDGE_STT_MODEL, EDGE_STT_PYTHON)।")


class _SpeechWorker:
    """One process per Mac app process, serialized by _inference."""
    def __init__(self):
        self.proc = self.idle = None

    def stop(self):
        if self.idle:
            self.idle.cancel()
            self.idle=None
        proc,self.proc=self.proc,None
        if proc:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()

    def expire(self,proc):
        with _inference:
            if self.proc is proc and self.idle is current_thread():
                self.stop()

    def run(self,cmd,env,pcm):
        args=[*cmd,"--worker"]
        if self.idle:
            self.idle.cancel()
        if not self.proc or self.proc.poll() is not None or self.proc.args!=args:
            self.stop()
            self.proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL,env=env)
        proc=self.proc
        deadline=Timer(75,proc.kill)
        deadline.daemon=True
        deadline.start()
        try:
            proc.stdin.write(len(pcm).to_bytes(4,"big")+pcm)
            proc.stdin.flush()
            line=proc.stdout.readline(16384)
            if not line.endswith(b"\n"):
                raise OSError("Incomplete speech response")
            result=json.loads(line)
            if not isinstance(result,str):
                raise OSError("Invalid speech response")
        except BaseException:
            self.stop()
            raise
        finally:
            deadline.cancel()
        self.idle=Timer(90,self.expire,args=(proc,))
        self.idle.daemon=True
        self.idle.start()
        return result


_worker=_SpeechWorker()
atexit.register(_worker.stop)


def transcribe(blob, *, clean=True, max_seconds=10):
    python, model = runtime()
    x = decode(blob)
    if not 6400 <= len(x) <= 16000*max_seconds or np.sqrt(np.mean(x*x)) < .003:
        raise UnclearVoice(f"শান্ত জায়গায় ১–{max_seconds} সেকেন্ড স্পষ্ট করে বলুন।")
    if clean:
        from modules.voice_personal import suppress_noise
        x = suppress_noise(x)
    if not _inference.acquire(False):
        raise RuntimeError("অন্য রেকর্ডিং যাচাই হচ্ছে। একটু পরে চেষ্টা করুন।")
    try:
        cmd=[python,"-I",Path(__file__).resolve().parents[1]/"scripts/local_speech.py",model]
        pcm=x.astype("<f4").tobytes()
        env={"PATH":os.defpath,"HOME":str(Path.home()),"HF_HUB_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1",
                 "HF_HUB_DISABLE_TELEMETRY":"1","OMP_NUM_THREADS":"2","OPENBLAS_NUM_THREADS":"2",
                 "MKL_NUM_THREADS":"2","TOKENIZERS_PARALLELISM":"false","LANG":"en_US.UTF-8"}
        # Linux holds a cross-process model lock for the lifetime of a request.
        if sys.platform=="darwin":
            return _worker.run(cmd,env,pcm)
        result=subprocess.run(cmd,input=pcm,capture_output=True,check=True,timeout=75,env=env)
        return result.stdout.decode("utf8").strip()
    except (OSError,subprocess.SubprocessError,UnicodeError,json.JSONDecodeError):
        raise RuntimeError("স্থানীয় মডেল চালানো যায়নি।") from None
    finally:
        _inference.release()


def guest_answer(text):
    words = re.sub(r"[।!?,.]+","",text.lower()).strip()
    now = datetime.now().astimezone()
    if words in ("সময়","সময়","সময় বলো","সময় বলো","এখন সময় কত","এখন সময় কত","কয়টা বাজে","কয়টা বাজে","time"):
        return now.strftime("এখন %H:%M")
    if words in ("আজ কত তারিখ","তারিখ","আজ কী বার","আজ কি বার","date"):
        day = ("সোম","মঙ্গল","বুধ","বৃহস্পতি","শুক্র","শনি","রবি")[now.weekday()]
        return now.strftime(f"আজ {day}বার, %d-%m-%Y")
    if words in ("সাহায্য","সাহায্য করো","help"):
        return "সময় ও তারিখ বলা যায়। ব্যক্তিগত তথ্য বা কাজের অনুমতি নেই।"
    return "বুঝতে পারিনি। বলুন ‘এখন সময় কত’, ‘আজ কত তারিখ’ বা ‘সাহায্য’।"


def digits(text):
    names = "শূন্য এক দুই তিন চার পাঁচ ছয় সাত আট নয়".split()
    text = text.replace("ছয়","ছয়").replace("নয়","নয়").translate(str.maketrans("০১২৩৪৫৬৭৮৯","0123456789"))
    for i, name in enumerate(names):
        text = text.replace(name,str(i))
    return re.sub(r"[\s।,.!?-]","",text)


REPORT_CHOICES = ("দৈনিক রিপোর্ট","হিসাব","বুকিং","রিমাইন্ডার","অ্যালার্ট","হিসাব ও বুকিং","এখন কী করব")


def _verify_report(cfg,blob,pin):
    from modules import owner_voice
    if not owner_voice.ready(cfg):
        raise owner_voice.OwnerRequired("আগে মালিকের কণ্ঠ নিবন্ধন করুন।")
    if not owner_voice.matches(cfg,blob):
        raise owner_voice.OwnerRequired("নিবন্ধিত কণ্ঠের সঙ্গে মিল পাওয়া যায়নি।")
    return owner_voice.verified_profile(cfg,pin)


def teach_report(cfg,blob,pin,label,*,persist=False):
    from modules.voice_shortcuts import features
    if label not in REPORT_CHOICES:
        raise ValueError("তালিকা থেকে রিপোর্ট বেছে নিন।")
    with _verify_report(cfg,blob,pin) as db:
        ref=features(blob)
        if persist is True:
            db.execute("CREATE TABLE IF NOT EXISTS report_shortcuts(label TEXT PRIMARY KEY, features BLOB NOT NULL)")
            db.execute("INSERT OR REPLACE INTO report_shortcuts VALUES(?,?)",(label,ref.astype("<f4").tobytes()))
        return ref


def owner_briefing(cfg,blob,pin,selection=None,*,shortcuts=None,use_saved=False):
    """One local, read-only turn with no chat history, tools or cloud fallback."""
    from contextlib import closing
    import sqlite3
    from modules.daily_assistant import daily_summary
    from modules.bangla_dialogue import report_request
    if selection is not None and selection not in REPORT_CHOICES:
        raise ValueError("তালিকা থেকে রিপোর্ট বেছে নিন।")
    with _verify_report(cfg,blob,pin) as db:
        if use_saved:
            from modules.voice_shortcuts import load_saved
            shortcuts=load_saved(db)
    if shortcuts is not None:
        from modules.voice_shortcuts import recognize
        if selection is not None or any(label not in REPORT_CHOICES for label in shortcuts):
            raise ValueError("রিপোর্টের ধরন ঠিক করুন।")
        selection=recognize(blob,shortcuts)
    text=selection or transcribe(blob)
    offset,sections=report_request(text)
    if not sections:
        return text, "শুধু দৈনিক রিপোর্ট, হিসাব, বুকিং, রিমাইন্ডার বা অ্যালার্ট জানতে পারবেন। কোনো কাজ করা হয়নি।"
    try:
        with closing(sqlite3.connect(cfg.db_path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            lines=daily_summary(db,sections,offset=offset)
    except sqlite3.Error:
        raise RuntimeError("রিপোর্টের ডেটা পাওয়া যায়নি। ড্যাশবোর্ডে সংশ্লিষ্ট বিভাগটি পরীক্ষা করুন।") from None
    return text, "\n".join(lines)
