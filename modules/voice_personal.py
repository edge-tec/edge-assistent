"""Speech-only processing. Speaker verification always uses the original audio."""
import io
import os
import re
import wave
import numpy as np
from modules.speaker_encoder import decode, UnclearVoice


def suppress_noise(samples):
    """Bounded spectral subtraction with overlapping 25 ms frames at 16 kHz."""
    x = np.asarray(samples, dtype=np.float32)
    if x.ndim != 1 or not np.isfinite(x).all() or len(x) < 6400:
        raise UnclearVoice("আরেকটু দীর্ঘ ও পরিষ্কার করে বলুন।")
    size, hop = 400, 160
    padded = np.pad(x - x.mean(), (size, size+hop))
    frames = np.lib.stride_tricks.sliding_window_view(padded,size)[::hop]
    window = np.hanning(size)
    spec = np.fft.rfft(frames * window,axis=1)
    power = np.abs(spec)**2
    floor = np.percentile(power,15,axis=0)
    gain = np.sqrt(np.clip(1-2*floor/(power+1e-10), .08, 1))
    gain[1:-1] = (gain[:-2]+2*gain[1:-1]+gain[2:])/4
    gain[:, :2] *= .08
    filtered = np.fft.irfft(spec*gain,axis=1)*window
    total = np.zeros(len(padded))
    weights = np.zeros(len(padded))
    for i, frame in enumerate(filtered):
        start = i*hop
        total[start:start+size] += frame
        weights[start:start+size] += window**2
    out = (total / np.maximum(weights,1e-8))[size:size+len(x)]
    return np.clip(out,-1,1).astype("f4")


def cleaned_wav(blob):
    audio = suppress_noise(decode(blob))
    buf = io.BytesIO()
    with wave.open(buf,"wb") as f:
        f.setparams((1,2,16000,0,"NONE","not compressed"))
        f.writeframes((audio*32767).astype("<i2").tobytes())
    return buf.getvalue()


def pronounce(text, words):
    if not words:
        return text
    # One pass avoids cascading substitutions. Bengali marks belong to words.
    table = {k.casefold():v for k,v in words.items()}
    pattern = "|".join(re.escape(k) for k in sorted(table,key=len,reverse=True))
    return re.sub(r"(?<![\w\u0980-\u09ff])(?:"+pattern+r")(?![\w\u0980-\u09ff])",
                  lambda m: table.get(m.group().casefold(),m.group()),text,flags=re.I)


def prepare_turn(blob, mime, recognition, clean):
    if recognition == "auto" and os.getenv("STT_PROVIDER","").lower() in ("whisper","local","offline"):
        recognition = "local"
    if recognition == "local":
        from modules.local_voice import transcribe
        text = transcribe(blob, clean=clean, max_seconds=20).strip()
        if not text:
            raise UnclearVoice("বাংলা বক্তব্য বোঝা যায়নি। আবার বলুন।")
        return {"transcript":text}
    if recognition != "auto":
        raise ValueError("অপরিচিত ভয়েস মোড।")
    if clean:
        return {"audio_bytes":cleaned_wav(blob),"mime_type":"audio/wav"}
    return {"audio_bytes":blob,"mime_type":mime}
