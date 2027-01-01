"""Video Review Folder Manager — lists newly created videos for review and auto-deletes them upon publish."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from config.settings import Settings
from database.db import VideoBrainDB

logger = logging.getLogger("modules.video_folder")

SKIP_DIRS = {".covers", "voice_cache", "reports", "clips", "temp", "__pycache__"}


def list_review_videos(settings: Settings, db: VideoBrainDB | None = None) -> list[dict[str, Any]]:
    """
    Scan settings.output_dir for all created MP4/MOV videos waiting for review.
    Pairs each file with metadata from video_brain.db when available.
    """
    out_dir = Path(settings.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Index DB rows by resolved file path & filename
    by_path: dict[str, dict[str, Any]] = {}
    by_name: dict[str, dict[str, Any]] = {}
    if db is not None:
        try:
            for row in db.list_videos(limit=200):
                fp = (row.get("file_path") or "").strip()
                if fp:
                    by_path[str(Path(fp).resolve())] = row
                    by_name[Path(fp).name] = row
        except Exception as exc:
            logger.warning("Could not load video metadata for review folder: %s", exc)

    items: list[dict[str, Any]] = []
    for p in out_dir.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() not in (".mp4", ".mov"):
            continue
        rel_parts = set(p.relative_to(out_dir).parts[:-1])
        if rel_parts.intersection(SKIP_DIRS) or any(part.startswith(".") for part in rel_parts):
            continue
        # Ignore intermediate scene clips
        if p.stem.startswith(("scene_", "clip_", "tmp_", "raw_")):
            continue

        stat = p.stat()
        resolved = str(p.resolve())
        if p.name == "film.mp4" and p.parent.name.startswith("skill_"):
            meta = dict(by_path.get(resolved) or {})
            try:
                board = json.loads((p.parent / "storyboard.json").read_text(encoding="utf-8"))
                if isinstance(board, dict):
                    for key in ("title", "topic"):
                        if not meta.get(key) and isinstance(board.get(key), str):
                            meta[key] = board[key].strip()
            except (OSError, ValueError):
                pass
            label = meta.get("title") or meta.get("topic") or "Skill video"
            meta["title"] = f"{label} · {p.parent.name[6:]}"
        else:
            meta = by_path.get(resolved) or by_name.get(p.name) or {}
        items.append(
            {
                "path": str(p),
                "relative_path": p.relative_to(out_dir).as_posix(),
                "name": p.name,
                "size_mb": round(stat.st_size / (1024 * 1024), 2),
                "modified_ts": stat.st_mtime,
                "created_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "title": meta.get("title") or p.stem.replace("_", " "),
                "topic": meta.get("topic") or "",
                "format": meta.get("format") or ("short" if "reel" in p.as_posix().lower() or "short" in p.as_posix().lower() else "video"),
                "hook_text": meta.get("hook_text") or "",
                "db_id": meta.get("id"),
            }
        )

    items.sort(key=lambda x: x["modified_ts"], reverse=True)
    return items


def cleanup_published_video(video_path: str | Path, db: VideoBrainDB | None = None) -> dict[str, Any]:
    """
    Immediately delete a published video file (and matching sidecar .srt/.ass files)
    from the Video Review Folder, while keeping its analytics & DB record intact.
    """
    vp = Path(video_path)
    deleted_files: list[str] = []

    if vp.exists() and vp.is_file():
        # Delete matching sidecars (.srt, .ass) alongside the video
        for ext in (".srt", ".ass"):
            sidecar = vp.with_suffix(ext)
            if sidecar.exists() and sidecar.is_file():
                try:
                    sidecar.unlink()
                    deleted_files.append(str(sidecar))
                except Exception as exc:
                    logger.warning("Failed to delete sidecar %s: %s", sidecar, exc)

        try:
            vp.unlink()
            deleted_files.append(str(vp))
            logger.info("Auto-deleted published video from Video Folder: %s", vp)
        except Exception as exc:
            logger.warning("Failed to delete published video %s: %s", vp, exc)
            return {"deleted": False, "error": str(exc), "deleted_files": deleted_files}

        # Clean up empty timestamped run folder inside output/ (never delete output/ root)
        parent = vp.parent
        try:
            if parent.name not in ("output", "") and parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        except Exception:
            pass

    if db is not None:
        try:
            with db.connect() as conn:
                conn.execute(
                    "UPDATE videos SET file_path = '' WHERE file_path = ? OR file_path = ?",
                    (str(vp), str(vp.resolve())),
                )
        except Exception as exc:
            logger.warning("Failed to clear file_path in videos table: %s", exc)

    return {"deleted": len(deleted_files) > 0, "deleted_files": deleted_files}


def delete_review_video(video_path: str | Path, db: VideoBrainDB | None = None) -> bool:
    """Manually delete an unpublished video from the Video Review Folder."""
    res = cleanup_published_video(video_path, db=db)
    vp = Path(video_path)
    # If the video lived in its own dedicated timestamped run subfolder, clean up leftover temp files in it
    parent = vp.parent
    if parent.name.endswith(("_fb_reel", "_short", "_long")) and parent.exists():
        try:
            shutil.rmtree(parent, ignore_errors=True)
        except Exception:
            pass
    return bool(res.get("deleted"))
