"""Select a build with libass for both video pipelines."""
import shutil
import subprocess
from functools import lru_cache


@lru_cache(maxsize=1)
def resolve_ffmpeg() -> str | None:
    system = shutil.which("ffmpeg")
    try:
        import imageio_ffmpeg
        bundled = imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError, OSError):
        bundled = None
    for binary in dict.fromkeys((system, bundled)):
        if not binary:
            continue
        try:
            result = subprocess.run([binary, "-hide_banner", "-filters"], capture_output=True,
                                    text=True, timeout=10, check=True)
        except (OSError, subprocess.SubprocessError):
            continue
        filters = {line.split()[1] for line in result.stdout.splitlines() if len(line.split()) >= 2}
        if {"ass", "subtitles"} <= filters:
            return binary
    return system or bundled
