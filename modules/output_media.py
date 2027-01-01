"""Resolve completed videos at the output root or in one render directory."""
from pathlib import Path


def output_video(root: Path, candidate: Path) -> Path:
    base = root.resolve()
    path = candidate.resolve()
    relative = path.relative_to(base)
    if len(relative.parts) not in (1, 2) or path.suffix.lower() not in {".mp4", ".mov"}:
        raise ValueError("Expected a rendered MP4 or MOV inside the output directory.")
    if not path.is_file():
        raise FileNotFoundError("Video file not found.")
    return relative


def list_output_videos(root: Path) -> list[Path]:
    videos = {}
    for pattern in ("*", "*/*"):
        for candidate in root.glob(pattern):
            try:
                video = root / output_video(root, candidate)
                videos[video] = video.stat().st_mtime
            except (ValueError, OSError, RuntimeError):
                continue
    return sorted(videos, key=videos.get, reverse=True)
