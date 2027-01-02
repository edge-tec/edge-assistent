"""Duration-preserving checks and level matching for individual speech clips."""
from pathlib import Path
import subprocess
import wave
import numpy as np

from modules.video_providers import ProvidersWaiting

RATE = 48000


class UnusableSpeech(ProvidersWaiting):
    def __init__(self, reason):
        super().__init__(120)
        self.args = (reason,)


def clean_pcm(path):
    """Decode mono speech. Preserve sample count so word timestamps stay aligned."""
    try:
        raw = subprocess.run(["ffmpeg","-nostdin","-v","error","-xerror","-i",str(path),
            "-map","0:a:0","-ar",str(RATE),"-ac","1","-f","f32le","pipe:1"],
            capture_output=True,check=True,timeout=90).stdout
    except (OSError,subprocess.SubprocessError) as exc:
        raise UnusableSpeech("Speech decoding failed") from exc
    samples = np.frombuffer(raw,dtype="<f4").copy()
    if len(samples)<RATE//6 or not np.isfinite(samples).all():
        raise UnusableSpeech("Empty or truncated speech")
    if np.mean(np.abs(samples)>=.999) > .002:
        raise UnusableSpeech("Clipped speech")
    samples -= np.mean(samples)
    # Measure only non-silent 20 ms windows. Avoid raising the noise floor in pauses.
    size = RATE//50
    windows = samples[:len(samples)//size*size].reshape(-1,size)
    levels = np.sqrt(np.mean(windows**2,axis=1))
    active = np.flatnonzero(levels > .0032)
    if len(active)<6 or np.max(levels)<.008:
        raise UnusableSpeech("Silent or inaudible speech")
    if np.diff(np.r_[-1,active,len(levels)]).max()>150:
        raise UnusableSpeech("Speech gap longer than three seconds")
    rms = np.sqrt(np.mean(levels[active]**2))
    gain = min(4., .1/float(rms), .84/float(np.max(np.abs(samples))))
    samples *= gain
    fade = np.linspace(0,1,RATE//250)
    samples[:len(fade)] *= fade
    samples[-len(fade):] *= fade[::-1]
    return np.rint(samples*32767).astype("<i2").tobytes()


def leveled_file(source, stem):
    pcm = clean_pcm(source)
    dest = Path(stem).with_suffix(".clean.wav")
    partial = dest.with_suffix(".tmp")
    with wave.open(str(partial),"wb") as out:
        out.setparams((1,2,RATE,0,"NONE","NONE"))
        out.writeframes(pcm)
    partial.replace(dest)
    return dest,len(pcm)/(2*RATE)
