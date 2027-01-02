"""Run the actual media clients without creating, rendering or publishing a job."""
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import requests

from config.settings import live_settings
from modules.bangla_studio import verify_neural
from modules.integration_status import DETAIL
from modules.media_connection import failure
from modules.pixabay import Pixabay, Unavailable


def check_video(cfg):
    pool = Pixabay(cfg.all_pixabay_keys(), cfg.db_path)
    hits = pool.search("river", 3, 6)
    source = "cached search" if pool.cached else "live search"
    print("Pixabay API ·", source, flush=True)
    for hit in hits:
        url = hit.get("videos", {}).get("tiny", {}).get("url", "")
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if parsed.scheme != "https" or not (host == "pixabay.com" or host.endswith(".pixabay.com")):
            continue
        with TemporaryDirectory() as folder:
            clip = Path(folder)/"sample.mp4"
            with requests.get(url, stream=True, timeout=(5,12), allow_redirects=False) as response:
                if response.status_code != 200:
                    raise Unavailable("invalid_response")
                with clip.open("wb") as out:
                    for chunk in response.iter_content(65536):
                        if out.tell()+len(chunk) > 32*1024**2:
                            raise Unavailable("invalid_response")
                        out.write(chunk)
            frame = subprocess.run(["ffmpeg","-nostdin","-v","error","-i",str(clip),
                "-frames:v","1","-vf","scale=16:16","-pix_fmt","rgb24","-f","rawvideo","pipe:1"],
                capture_output=True, check=True, timeout=20).stdout
            if len(frame) == 768:
                return "live MP4 decoded · " + source
    raise Unavailable("invalid_response")


def check_voice(cfg):
    voice = cfg.tts_voice if cfg.tts_voice.startswith("bn-") else "bn-BD-NabanitaNeural"
    _, seconds = verify_neural(voice)
    return f"{voice} · {seconds}s · audio and word timing verified"


def main():
    cfg = live_settings()
    result = 0
    for name, test in (("Pixabay",check_video),("Bengali Neural Voice",check_voice)):
        print(name, "…", flush=True)
        try:
            print("PASS ·",test(cfg),flush=True)
        except Exception as exc:
            state = exc.state if isinstance(exc, Unavailable) else failure(exc)
            print("FAIL ·",DETAIL.get(state,type(exc.__cause__ or exc).__name__),flush=True)
            result = 1
    return result


if __name__ == "__main__":
    raise SystemExit(main())
