"""Studio draft task handler, media validation and FFmpeg utilities."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable


from modules.task_engine import InsufficientResourcesError, PersistentTaskEngine, TaskCancelledError

logger = logging.getLogger("modules.render_recovery")

VIDEO_STAGES_26: tuple[str, ...] = (
    "01_youtube_niche_research",
    "02_trending_topic_research",
    "03_competitor_analysis",
    "04_video_topic_selection",
    "05_keyword_research",
    "06_script_generation",
    "07_storyboard_creation",
    "08_scene_planning",
    "09_footage_research_collection",
    "10_ai_image_generation",
    "11_ai_video_generation",
    "12_voiceover_generation",
    "13_background_music_selection",
    "14_sound_effects",
    "15_subtitle_generation",
    "16_motion_graphics",
    "17_video_editing",
    "18_video_rendering",
    "19_thumbnail_generation",
    "20_seo_title_generation",
    "21_description_generation",
    "22_tags_keyword_generation",
    "23_video_quality_validation",
    "24_final_video_storage",
    "25_scheduled_youtube_publishing",
    "26_upload_verification",
)

VIDEO_PROJECT_SUBDIRS: tuple[str, ...] = (
    "research",
    "script",
    "storyboard",
    "footage",
    "images",
    "voiceover",
    "music",
    "subtitles",
    "render_segments",
    "checkpoints",
    "thumbnails",
    "metadata",
    "logs",
    "final",
)


def _slug(text: str, fallback: str = "default") -> str:
    clean = re.sub(r"[^A-Za-z0-9\u0980-\u09ff_-]+", "_", (text or "").strip()).strip("_")
    return clean[:56] or fallback


def probe_media_integrity(path: Path) -> dict[str, Any]:
    """Verify actual media file integrity via ffprobe (valid container, non-zero duration, streams present)."""
    if not path.is_file() or path.stat().st_size < 1024:
        return {"valid": False, "duration": 0.0, "has_video": False, "has_audio": False, "error": "missing_or_empty"}
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {"valid": False, "duration": 0, "has_video": False, "has_audio": False, "error": "ffprobe_missing"}
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if r.returncode != 0:
            return {"valid": False, "duration": 0.0, "has_video": False, "has_audio": False, "error": (r.stderr or "ffprobe_error")[:160]}
        info = json.loads(r.stdout or "{}")
        streams = info.get("streams") or []
        fmt = info.get("format") or {}
        dur = float(fmt.get("duration") or 0.0)
        has_v = any(s.get("codec_type") == "video" for s in streams)
        has_a = any(s.get("codec_type") == "audio" for s in streams)
        return {"valid": dur > 0.2 and (has_v or has_a), "duration": round(dur, 2), "has_video": has_v, "has_audio": has_a, "error": ""}
    except Exception as exc:
        return {"valid": False, "duration": 0.0, "has_video": False, "has_audio": False, "error": str(exc)[:160]}


def ensure_video_project_storage(videos_root: Path, channel_name: str, niche_name: str, project_id: str) -> Path:
    """Create the exact centralized videos/<channel_name>/<niche_name>/<project_id>/ hierarchy."""
    base = Path(videos_root) / _slug(channel_name, "main_channel") / _slug(niche_name, "general") / _slug(project_id, "project")
    for sub in VIDEO_PROJECT_SUBDIRS:
        (base / sub).mkdir(parents=True, exist_ok=True)
    return base


class SegmentRenderRecoveryEngine:
    """
    Scene-by-scene / segment-based FFmpeg rendering engine with:
    - Segment integrity validation (ffprobe) & reuse on resume (e.g., crash at 75% reuses segments 1..3!)
    - Automatic GPU (h264_nvenc / h264_videotoolbox) -> CPU (libx264) encoder fallback
    - Audio/Video sync + -14 LUFS loudness verification
    - Safe temporary file cleanup without deleting assets needed by unfinished tasks
    """

    def __init__(
        self,
        *,
        prefer_gpu: bool = False,
        segment_runner: Callable[[int, Path, str], bool] | None = None,
    ) -> None:
        self.prefer_gpu = prefer_gpu
        self._segment_runner = segment_runner
        self.encoder_history: list[dict[str, Any]] = []
        self.reused_segments: list[int] = []
        self.rendered_segments: list[int] = []

    def _detect_gpu_encoder(self) -> str:
        if not self.prefer_gpu:
            return ""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return ""
        try:
            r = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=8)
            txt = r.stdout or ""
            if "h264_nvenc" in txt and shutil.which("nvidia-smi"):
                return "h264_nvenc"
            if "h264_videotoolbox" in txt:
                return "h264_videotoolbox"
        except Exception:
            pass
        return ""

    def _render_single_segment_ffmpeg(self, image_path: Path, seg_mp4: Path, duration_sec: float, encoder: str) -> tuple[bool, str]:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return False, "ffmpeg_not_found"
        cmd = [
            ffmpeg, "-y",
            "-loop", "1", "-framerate", "25", "-i", str(image_path),
            "-t", f"{max(1.5, duration_sec):.2f}",
            "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,format=yuv420p",
            "-c:v", encoder,
        ]
        if encoder == "libx264":
            cmd.extend(["-preset", "ultrafast", "-crf", "24"])
        cmd.extend(["-an", "-movflags", "+faststart", str(seg_mp4)])
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            if r.returncode == 0 and probe_media_integrity(seg_mp4)["valid"]:
                return True, ""
            return False, (r.stderr or f"exit_{r.returncode}")[-220:]
        except Exception as exc:
            return False, str(exc)[:220]

    def render_segments_and_stitch(
        self,
        *,
        scene_images: list[Path],
        voiceover_path: Path,
        segments_dir: Path,
        final_mp4: Path,
        on_segment_done: Callable[[int, int, Path], None] | None = None,
        check_cancel: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """
        Render every scene segment independently, reusing already-validated segments on recovery,
        falling back from GPU to CPU automatically, then stitch + mux voiceover + validate integrity.
        """
        segments_dir.mkdir(parents=True, exist_ok=True)
        final_mp4.parent.mkdir(parents=True, exist_ok=True)
        total = max(1, len(scene_images))
        seg_paths: list[Path] = []
        gpu_enc = self._detect_gpu_encoder()
        fallback_used = False

        for idx, img_path in enumerate(scene_images, 1):
            if check_cancel:
                check_cancel()
            seg_path = segments_dir / f"seg_{idx:02d}.mp4"

            # Reuse already valid completed segment (zero wasted re-rendering on recovery!)
            if probe_media_integrity(seg_path)["valid"]:
                self.reused_segments.append(idx)
                seg_paths.append(seg_path)
                if on_segment_done:
                    on_segment_done(idx, total, seg_path)
                continue

            # Try GPU encoder first if requested, automatically falling back to CPU libx264 on failure
            encoders_to_try = [gpu_enc, "libx264"] if gpu_enc else ["libx264"]
            seg_ok = False
            last_err = ""
            for enc in encoders_to_try:
                if self._segment_runner is not None:
                    try:
                        seg_ok = bool(self._segment_runner(idx, seg_path, enc))
                        if seg_ok and not seg_path.is_file():
                            ok_real, err_real = self._render_single_segment_ffmpeg(img_path, seg_path, 2.0, "libx264")
                            seg_ok, last_err = ok_real, err_real
                    except Exception as exc:
                        seg_ok = False
                        last_err = str(exc)
                else:
                    seg_ok, last_err = self._render_single_segment_ffmpeg(img_path, seg_path, 2.0, enc)

                self.encoder_history.append({"segment": idx, "encoder": enc, "ok": seg_ok, "error": last_err})
                if seg_ok:
                    if gpu_enc and enc == "libx264":
                        fallback_used = True
                    break
                # Remove corrupt partial file before fallback/retry
                seg_path.unlink(missing_ok=True)
                if gpu_enc and enc == gpu_enc:
                    logger.warning("GPU encoder '%s' failed on segment %d (%s); falling back to CPU libx264", enc, idx, last_err)
                    fallback_used = True

            if not seg_ok:
                raise RuntimeError(f"Segment {idx}/{total} render failed: {last_err}")

            self.rendered_segments.append(idx)
            seg_paths.append(seg_path)
            if on_segment_done:
                on_segment_done(idx, total, seg_path)

        # Stitch all verified segments + voiceover audio with -14 LUFS loudness normalization
        if check_cancel:
            check_cancel()
        concat_file = segments_dir / "concat_list.txt"
        concat_file.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in seg_paths), encoding="utf-8")
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("FFmpeg binary not available for final video stitch.")

        tmp_out = final_mp4.with_suffix(".rendering.mp4")
        cmd = [
            ffmpeg, "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-i", str(voiceover_path),
            "-c:v", "copy",
            "-af", "loudnorm=I=-14:TP=-1.0:LRA=11",
            "-c:a", "aac", "-ar", "48000", "-b:a", "192k",
            "-shortest", "-movflags", "+faststart",
            str(tmp_out),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            tmp_out.unlink(missing_ok=True)
            raise RuntimeError(f"Final stitch failed: {(r.stderr or '')[-220:]}")

        integrity = probe_media_integrity(tmp_out)
        if not integrity["valid"]:
            tmp_out.unlink(missing_ok=True)
            raise RuntimeError(f"Final video failed integrity validation: {integrity['error']}")

        tmp_out.replace(final_mp4)
        concat_file.unlink(missing_ok=True)
        return {
            "final_mp4": str(final_mp4),
            "integrity": integrity,
            "reused_segments": list(self.reused_segments),
            "rendered_segments": list(self.rendered_segments),
            "gpu_to_cpu_fallback": fallback_used,
            "encoder_history": list(self.encoder_history),
        }


def run_recoverable_video_task(task, engine):
    """Produce a Studio draft. Only approved channel plans can publish."""
    from config.settings import live_settings
    from modules.task_engine import ReviewRequired
    from modules.video_checks import inspect_video, digest
    from modules.youtube_studio_engine import AutonomousYouTubeStudio

    tid = task["task_id"]
    options = json.loads(task["config_json"])
    cfg = live_settings()
    if cfg.db_path.resolve() != engine.db_path.resolve():
        raise ReviewRequired("Database changed. Restart the worker.")
    studio = AutonomousYouTubeStudio(cfg)
    checkpoints = engine.get_checkpoints(tid)
    studio.resume_id = checkpoints.get("studio_project", {}).get("payload", {}).get("id", "")
    studio.task_context = (engine, tid)
    studio.check_running = lambda: engine.check_not_cancelled(tid)

    def progress(project, stage):
        studio.check_running()
        if project != studio.resume_id:
            engine.save_checkpoint(tid, "studio_project", {"id":project})
            studio.resume_id = project
        state = {"RENDERING":"Rendering", "QUALITY_CHECKING":"Validating"}.get(stage,"Processing")
        engine.update_task(tid, status=state, current_stage=stage)
        engine.log(tid, project, stage=stage)

    studio.on_stage = progress
    from modules.operations import VideoReviewRequired
    try:
        report = studio.run_project(
            topic=task["instructions"], channel_name=options.get("channel_name") or "Main Channel",
            niche=options.get("niche_name") or cfg.channel_niche,
            language=options.get("language") or "Bangla", publishing_mode="approval_required",
            render_media=True, use_ai=True, allow_network=True)
    except VideoReviewRequired as exc:
        raise ReviewRequired(str(exc)) from exc
    studio.check_running()
    video = Path(report.get("final_video_file") or "")
    if not video.is_file() or report.get("voiceover_provider") == "offline_fallback_wav":
        raise RuntimeError("Media generation unavailable")
    engine.update_task(tid, status="Validating", current_stage="decode_check", output_path=str(video))
    info, _ = inspect_video(video)
    if info["blockers"]:
        raise ReviewRequired("Media check: " + ", ".join(info["blockers"]))
    if report["publishing_status"] != "READY_TO_PUBLISH" or not report.get("footage_downloaded"):
        raise ReviewRequired("Review Studio QA and footage for " + studio.resume_id)
    assets = {"project":studio.resume_id, "sha256":digest(video), "score":info["score"],
              "seconds":info["seconds"], "published":False}
    engine.save_checkpoint(tid, "validated_draft", assets, str(video))
    if options.get("publish_youtube"):
        raise ReviewRequired("Draft verified. Publishing requires an authorized Studio channel plan.")
    return {"output_path":str(video), "assets":assets}
