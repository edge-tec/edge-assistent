"""Local 16 kHz Chatterbox speaker inference. Only the pinned tensor data is read."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
import numpy as np

from src.ffmpeg_tools import resolve_ffmpeg

WEIGHTS_SHA = "f0921cab452fa278bc25cd23ffd59d36f816d7dc5181dd1bef9751a7fb61f63c"
MAX_BYTES = 8 * 1024 * 1024


class UnclearVoice(ValueError):
    pass


@lru_cache(maxsize=1)
def weights():
    custom = os.getenv("EDGE_SPEAKER_MODEL")
    bundled = Path(__file__).resolve().parents[1]/".voice-local"/"ve.safetensors"
    if not custom and bundled.is_file():
        custom = str(bundled)
    hub = Path(os.getenv("HF_HUB_CACHE", Path.home()/".cache/huggingface/hub"))
    path = Path(custom) if custom else hub/"models--ResembleAI--chatterbox"/"blobs"/WEIGHTS_SHA
    if not path.is_file() or path.stat().st_size != 5695784:
        raise RuntimeError("স্পিকার মডেল পাওয়া যায়নি। EDGE_SPEAKER_MODEL পরীক্ষা করুন।")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != WEIGHTS_SHA:
        raise RuntimeError("স্পিকার মডেল যাচাই হয়নি।")
    end = 8 + int.from_bytes(data[:8], "little")
    return {key: np.frombuffer(data, "<f4", count=int(np.prod(meta["shape"])),
                               offset=end+meta["data_offsets"][0]).reshape(meta["shape"])
            for key, meta in json.loads(data[8:end]).items() if key != "__metadata__"}


def decode(blob):
    if not 0 < len(blob) <= MAX_BYTES:
        raise UnclearVoice("রেকর্ডিং ৮ MB-এর মধ্যে রাখুন।")
    cmd = [resolve_ffmpeg() or "ffmpeg","-nostdin","-v","error","-protocol_whitelist","pipe",
           "-format_whitelist","wav,mp3,ogg,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,flac,aac",
           "-i","pipe:0","-vn","-t","61","-ac","1","-ar","16000","-f","s16le","pipe:1"]
    try:
        out = subprocess.run(cmd,input=blob,capture_output=True,timeout=8,check=True)
    except (OSError,subprocess.SubprocessError):
        raise UnclearVoice("অডিও পড়া যায়নি। আবার রেকর্ড করুন।") from None
    if len(out.stdout) >= 61*32000:
        raise UnclearVoice("একবারে এক মিনিটের কম বলুন।")
    return np.frombuffer(out.stdout,"<i2").astype("f4") / 32768


@lru_cache(maxsize=1)
def mel_filters():
    # Slaney scale, 40 triangular filters over the 201 FFT bins.
    m = np.linspace(0,15+np.log(8)*27/np.log(6.4),42)
    hz = np.where(m<15,m*1000/15,1000*np.exp((m-15)*np.log(6.4)/27))
    diff = hz[:,None]-np.arange(201)*40
    slopes = np.minimum(-diff[:-2]/np.diff(hz)[:-1,None],diff[2:]/np.diff(hz)[1:,None])
    return (np.maximum(0,slopes)*2/(hz[2:]-hz[:-2])[:,None]).astype("f4")


def encode(mels):
    w = weights()
    x = mels
    for layer in range(3):
        tag = f"_l{layer}"
        features = x @ w["lstm.weight_ih"+tag].T + w["lstm.bias_ih"+tag] + w["lstm.bias_hh"+tag]
        state = np.zeros((len(x),256),dtype="f4")
        history = np.zeros((len(x),160,256),dtype="f4")
        for t in range(160):
            gates = features[:,t] + history[:,t-1] @ w["lstm.weight_hh"+tag].T
            candidate = np.tanh(gates[:,512:768])
            sigmoid = 1/(1+np.exp(-np.clip(gates,-70,70)))
            state = sigmoid[:,256:512]*state + sigmoid[:,:256]*candidate
            history[:,t] = sigmoid[:,768:]*np.tanh(state)
        x = history
    return unit(np.maximum(0,x[:,-1] @ w["proj.weight"].T + w["proj.bias"]))


def unit(x):
    return x / np.maximum(1e-8,np.linalg.norm(x,axis=-1,keepdims=True))


def embeddings(blob, enroll=False):
    audio = decode(blob)
    frames = audio[:len(audio)//320*320].reshape(-1,320)
    if len(frames)<50:
        raise UnclearVoice("আরেকটু দীর্ঘ বাক্য বলুন।")
    rms = np.sqrt(np.mean(frames**2,axis=1))
    loud = np.percentile(rms,99)
    active = rms > max(.003,loud*.08)
    if active.sum() < (200 if enroll else 45) or loud < .007 or np.percentile(rms,10) > loud*.65:
        raise UnclearVoice("কণ্ঠ পরিষ্কার নয়। শান্ত জায়গায় মাইকের কাছে আবার বলুন।")
    # Keep boundaries and short pauses, remove long gaps before windowing.
    keep = np.convolve(active.astype(int),np.ones(9),mode="same")>0
    samples = frames[keep].reshape(-1)
    samples = np.clip(samples*(.12/loud),-1,1)
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(samples,200,mode="reflect"),400)[::160]
    power = np.abs(np.fft.rfft(windows*np.hanning(401)[:-1],axis=1))**2
    mel = power.astype("f4") @ mel_filters().T
    if len(mel)<160:
        mel = np.pad(mel,((0,160-len(mel)),(0,0)))
    starts = np.linspace(0,len(mel)-160,1+int(np.ceil((len(mel)-160)/80)),dtype=int)
    return encode(np.stack([mel[i:i+160] for i in starts]))
