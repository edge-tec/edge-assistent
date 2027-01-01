"""Local acoustic shortcuts for fixed, read-only reports."""
import numpy as np
from modules.speaker_encoder import decode, mel_filters, unit, UnclearVoice


def features(blob):
    samples = decode(blob)
    if not 16000 <= len(samples) <= 160000:
        raise UnclearVoice("১–১০ সেকেন্ডের একটি বাক্য বলুন।")
    frames = np.lib.stride_tricks.sliding_window_view(samples,400)[::320]
    level = np.sqrt(np.mean(frames**2,axis=1))
    active = np.flatnonzero(level > max(.003,np.percentile(level,98)*.05))
    if len(active)<40:
        raise UnclearVoice("আরেকটু স্পষ্ট ও দীর্ঘ বাক্য বলুন।")
    frames = frames[active[0]:active[-1]+1]
    energy = np.abs(np.fft.rfft(frames*np.hanning(400),axis=1))**2
    mel = np.log1p(energy @ mel_filters().T * (10000/max(energy.max(),1e-9)))
    # Normalize per band, smooth over adjacent frames, then compare spectra.
    mel -= mel.mean(axis=0)
    return unit(mel[:-2]+2*mel[1:-1]+mel[2:]).astype("f4")


def distance(a,b):
    """Banded dynamic time warping with a penalty for repeated frames."""
    n,m = len(a),len(b)
    if min(n,m) < .7*max(n,m):
        return float("inf")
    costs = np.clip(1-a@b.T,0,2)
    prev = [0.]+[float("inf")]*m
    radius = max(5,round(m*.15))
    for i,row in enumerate(costs,1):
        mid = round(i*m/n)
        cur = [float("inf")]*(m+1)
        for j in range(max(1,mid-radius),min(m,mid+radius)+1):
            cur[j] = float(row[j-1])+min(prev[j-1],prev[j]+.12,cur[j-1]+.12)
        prev = cur
    return prev[m]/max(n,m)


def recognize(blob,templates):
    query=features(blob)
    ranked=sorted((distance(query,ref),label) for label,ref in templates.items())
    if not ranked or not ranked[0][0] <= .16 or (len(ranked)>1 and ranked[1][0]-ranked[0][0]<.06):
        raise UnclearVoice("শেখানো বাক্যের সঙ্গে স্পষ্ট মিল নেই। আবার বলুন বা রিপোর্ট বেছে নিন।")
    return ranked[0][1]


def saved_labels(cfg):
    from contextlib import closing
    import sqlite3
    from modules import owner_voice
    if not owner_voice.ready(cfg):
        return []
    with closing(sqlite3.connect(owner_voice._path(cfg).resolve().as_uri()+"?mode=ro",uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_shortcuts'").fetchone():
            return []
        return [r[0] for r in db.execute("SELECT label FROM report_shortcuts ORDER BY label")]


def load_saved(db):
    from modules.local_voice import REPORT_CHOICES
    result={}
    db.execute("CREATE TABLE IF NOT EXISTS report_shortcuts(label TEXT PRIMARY KEY, features BLOB NOT NULL)")
    for label,raw in db.execute("SELECT label, features FROM report_shortcuts"):
        if label not in REPORT_CHOICES or not isinstance(raw,bytes) or len(raw)%160 or not 38*160<=len(raw)<=500*160:
            raise UnclearVoice("সেভ করা বাক্য পড়া যায়নি। সেটি সরিয়ে আবার শেখান।")
        ref=np.frombuffer(raw,"<f4").reshape(-1,40)
        if not np.isfinite(ref).all():
            raise UnclearVoice("সেভ করা বাক্যটি আবার শেখান।")
        result[label]=ref
    return result


def forget_saved(cfg,pin,label):
    from modules.owner_voice import verified_profile
    with verified_profile(cfg,pin) as db:
        if not db.execute("DELETE FROM report_shortcuts WHERE label=?",(label,)).rowcount:
            raise ValueError("বাক্যটি আর সেভ করা নেই।")
