"""MoviePy + FFmpeg video assembly with transitions, Ken Burns AI visuals, ASS captions, watermark, and BGM ducking."""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from moviepy import AudioFileClip, ColorClip, VideoClip, VideoFileClip, concatenate_videoclips, vfx

from src.ffmpeg_tools import resolve_ffmpeg
from src.ai_visuals import render_ken_burns_clip
from src.config import FormatSpec
from src.models import SceneAsset

logger = logging.getLogger(__name__)


class VideoAssembler:
    """Combines stock/AI visuals, voiceovers, transitions, watermark, BGM auto-ducking, and subtitles into MP4."""

    def assemble(
        self,
        scene_assets: list[SceneAsset],
        format_spec: FormatSpec,
        output_path: Path,
        subtitle_path: Path | None = None,
        burn_subtitles: bool = True,
        subtitle_font: str = "Noto Sans Bengali",
        enable_transitions: bool = True,
        transition_duration: float = 0.25,
        bgm_path: Path | None = None,
        bgm_volume: float = 0.22,
        bgm_ducking: bool = True,
        watermark_path: Path | None = None,
        watermark_position: str = "top-right",
        watermark_opacity: float = 0.75,
        temp_dir: Path | None = None,
    ) -> tuple[Path, list[str]]:
        """Assemble all scene clips with synchronized audio and FFmpeg post-production."""
        if not scene_assets:
            raise ValueError("No scene assets provided for video assembly.")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        work_dir = temp_dir or output_path.parent
        warnings: list[str] = []

        opened_clips: list[VideoClip] = []
        opened_audio: list[AudioFileClip] = []
        scene_clips: list[VideoClip] = []

        has_subtitles = bool(burn_subtitles and subtitle_path and subtitle_path.exists())
        has_bgm = bool(bgm_path and bgm_path.exists())
        has_watermark = bool(watermark_path and watermark_path.exists())
        needs_ffmpeg_post = has_subtitles or has_bgm or has_watermark

        raw_render_path = (
            output_path.with_name(f"{output_path.stem}_raw.mp4")
            if needs_ffmpeg_post
            else output_path
        )

        try:
            total_scenes = len(scene_assets)
            for idx, asset in enumerate(scene_assets):
                audio_clip = AudioFileClip(str(asset.audio_path))
                opened_audio.append(audio_clip)
                target_duration = max(0.5, float(audio_clip.duration))

                visual_clip = self._build_scene_visual(
                    asset=asset,
                    scene_index=idx,
                    target_duration=target_duration,
                    spec=format_spec,
                    work_dir=work_dir,
                    opened_clips=opened_clips,
                    warnings=warnings,
                )

                # Smooth visual dip/fade transitions at scene boundaries without drifting audio/subtitle sync
                if enable_transitions and target_duration > (transition_duration * 2.5):
                    effects = []
                    if idx > 0:
                        effects.append(vfx.FadeIn(transition_duration))
                    if idx < total_scenes - 1:
                        effects.append(vfx.FadeOut(transition_duration))
                    if effects:
                        visual_clip = visual_clip.with_effects(effects)

                synced_clip = visual_clip.with_audio(audio_clip).with_duration(target_duration)
                scene_clips.append(synced_clip)

            final_clip = concatenate_videoclips(scene_clips, method="compose")
            opened_clips.append(final_clip)

            logger.info(
                "Rendering base video (%dx%d @ %dfps) to %s...",
                format_spec.width,
                format_spec.height,
                format_spec.fps,
                raw_render_path,
            )
            final_clip.write_videofile(
                str(raw_render_path),
                fps=format_spec.fps,
                codec="libx264",
                audio_codec="aac",
                audio_bitrate="192k",
                preset="medium",
                threads=4,
                logger=None,
            )
        finally:
            for clip in reversed(scene_clips):
                _safe_close(clip)
            for clip in reversed(opened_clips):
                _safe_close(clip)
            for audio in reversed(opened_audio):
                _safe_close(audio)

        if needs_ffmpeg_post:
            ok = self._run_ffmpeg_post_production(
                input_video=raw_render_path,
                output_video=output_path,
                format_spec=format_spec,
                subtitle_path=subtitle_path if has_subtitles else None,
                subtitle_font=subtitle_font,
                bgm_path=bgm_path if has_bgm else None,
                bgm_volume=bgm_volume,
                bgm_ducking=bgm_ducking,
                watermark_path=watermark_path if has_watermark else None,
                watermark_position=watermark_position,
                watermark_opacity=watermark_opacity,
            )
            if ok:
                raw_render_path.unlink(missing_ok=True)
            else:
                warnings.append(
                    "FFmpeg post-production (subtitles/BGM/watermark) encountered an error; "
                    "delivered clean base MP4."
                )
                shutil.move(str(raw_render_path), str(output_path))

        return output_path, warnings

    def _build_scene_visual(
        self,
        asset: SceneAsset,
        scene_index: int,
        target_duration: float,
        spec: FormatSpec,
        work_dir: Path,
        opened_clips: list[VideoClip],
        warnings: list[str],
    ) -> VideoClip:
        """Load stock video, or animate AI image with Ken Burns, or fall back to dark backdrop."""
        # 1. Stock video clip
        if asset.video_path and asset.video_path.exists():
            try:
                raw = VideoFileClip(str(asset.video_path)).without_audio()
                opened_clips.append(raw)

                fitted = _fit_cover(raw, spec.width, spec.height)
                if fitted.duration < target_duration:
                    fitted = fitted.with_effects([vfx.Loop(duration=target_duration)])
                else:
                    fitted = fitted.subclipped(0, target_duration)
                return fitted
            except Exception as exc:
                msg = (
                    f"Scene {asset.scene.scene_number}: failed reading stock clip "
                    f"({exc}); trying AI image or backdrop."
                )
                logger.warning(msg)
                warnings.append(msg)

        # 2. AI-generated image animated with Ken Burns zoompan
        if asset.image_path and asset.image_path.exists():
            kb_mp4 = work_dir / f"scene_{asset.scene.scene_number:02d}_kenburns.mp4"
            rendered = render_ken_burns_clip(
                image_path=asset.image_path,
                duration=target_duration,
                width=spec.width,
                height=spec.height,
                fps=spec.fps,
                output_mp4=kb_mp4,
                zoom_in=(scene_index % 2 == 0),
            )
            if rendered and rendered.exists():
                try:
                    kb_clip = VideoFileClip(str(rendered)).without_audio()
                    opened_clips.append(kb_clip)
                    return kb_clip.with_duration(target_duration)
                except Exception as exc:
                    logger.warning("Failed reading Ken Burns clip for scene %d: %s", asset.scene.scene_number, exc)

        # 3. Clean dark slate backdrop fallback
        fallback = ColorClip(
            size=(spec.width, spec.height),
            color=(18, 22, 32),
            duration=target_duration,
        )
        opened_clips.append(fallback)
        return fallback

    @staticmethod
    def _run_ffmpeg_post_production(
        input_video: Path,
        output_video: Path,
        format_spec: FormatSpec,
        subtitle_path: Path | None,
        subtitle_font: str,
        bgm_path: Path | None,
        bgm_volume: float,
        bgm_ducking: bool,
        watermark_path: Path | None,
        watermark_position: str,
        watermark_opacity: float,
    ) -> bool:
        """Apply watermark overlay, ASS/SRT subtitle burn-in, and BGM auto-ducking in one FFmpeg pass."""
        ffmpeg_bin = resolve_ffmpeg()
        if not ffmpeg_bin:
            logger.warning("FFmpeg binary not found for post-production.")
            return False

        inputs: list[str] = ["-i", str(input_video)]
        next_idx = 1

        wm_idx: int | None = None
        if watermark_path and watermark_path.exists():
            inputs.extend(["-i", str(watermark_path)])
            wm_idx = next_idx
            next_idx += 1

        bgm_idx: int | None = None
        if bgm_path and bgm_path.exists():
            inputs.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
            bgm_idx = next_idx
            next_idx += 1

        filter_parts: list[str] = []
        v_label = "0:v"

        # 1. Watermark / Channel Logo overlay
        if wm_idx is not None:
            wm_width = max(80, int(format_spec.width * 0.13))
            alpha = max(0.1, min(1.0, watermark_opacity))
            pos_map = {
                "top-right": "W-w-36:36",
                "top-left": "36:36",
                "bottom-right": "W-w-36:H-h-36",
                "bottom-left": "36:H-h-36",
            }
            xy = pos_map.get(watermark_position, "W-w-36:36")
            filter_parts.append(
                f"[{wm_idx}:v]scale={wm_width}:-1,format=rgba,colorchannelmixer=aa={alpha:.2f}[wm]"
            )
            filter_parts.append(f"[{v_label}][wm]overlay={xy}[v_wm]")
            v_label = "v_wm"

        # 2. Subtitles (Viral ASS or Classic SRT)
        if subtitle_path and subtitle_path.exists():
            escaped_sub = (
                str(subtitle_path.resolve())
                .replace("\\", "\\\\")
                .replace(":", "\\:")
                .replace("'", "\\'")
            )
            if subtitle_path.suffix.lower() == ".ass":
                filter_parts.append(f"[{v_label}]ass='{escaped_sub}'[v_sub]")
            else:
                style = (
                    f"FontName={subtitle_font},FontSize={format_spec.subtitle_font_size},Bold=1,"
                    "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                    "BackColour=&H80000000,BorderStyle=1,Outline=2,Shadow=1,"
                    "Alignment=2,MarginV=40"
                )
                filter_parts.append(f"[{v_label}]subtitles='{escaped_sub}':force_style='{style}'[v_sub]")
            v_label = "v_sub"

        # 3. Background Music + Auto-Ducking (sidechaincompress)
        a_label = "0:a"
        audio_reencode = False
        if bgm_idx is not None:
            audio_reencode = True
            vol = max(0.02, min(1.0, bgm_volume))
            if bgm_ducking:
                # Split voice so one copy drives sidechaincompress and the other stays clean in the mix
                filter_parts.append("[0:a]asplit=2[voice_main][voice_sc]")
                filter_parts.append(f"[{bgm_idx}:a]volume={vol:.2f}[bgm_vol]")
                filter_parts.append(
                    "[bgm_vol][voice_sc]sidechaincompress="
                    "threshold=0.03:ratio=8:attack=120:release=450[bgm_ducked]"
                )
                filter_parts.append(
                    "[voice_main][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[a_out]"
                )
            else:
                filter_parts.append(f"[{bgm_idx}:a]volume={vol:.2f}[bgm_vol]")
                filter_parts.append(
                    "[0:a][bgm_vol]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[a_out]"
                )
            a_label = "a_out"

        cmd = [ffmpeg_bin, "-y", *inputs]
        if filter_parts:
            cmd.extend(["-filter_complex", ";".join(filter_parts)])

        v_map = f"[{v_label}]" if v_label != "0:v" else "0:v"
        a_map = f"[{a_label}]" if a_label != "0:a" else "0:a"
        cmd.extend(["-map", v_map, "-map", a_map])

        if v_label != "0:v":
            cmd.extend(["-c:v", "libx264", "-preset", "medium", "-crf", "20"])
        else:
            cmd.extend(["-c:v", "copy"])

        if audio_reencode:
            cmd.extend(["-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.extend(["-c:a", "copy"])

        cmd.extend(["-shortest", "-movflags", "+faststart", str(output_video)])

        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            logger.warning("FFmpeg post-production failed: %s", result.stderr[-600:])
            return False
        return output_video.exists() and output_video.stat().st_size > 0


def _fit_cover(clip: VideoClip, target_w: int, target_h: int) -> VideoClip:
    """Scale and center-crop a clip to completely fill target_w x target_h."""
    src_w, src_h = clip.size
    if src_w <= 0 or src_h <= 0:
        return clip.resized((target_w, target_h))

    scale = max(target_w / src_w, target_h / src_h)
    new_w = int(round(src_w * scale))
    new_h = int(round(src_h * scale))

    resized = clip.resized((new_w, new_h))
    return resized.cropped(
        x_center=new_w / 2,
        y_center=new_h / 2,
        width=target_w,
        height=target_h,
    )


def _safe_close(clip: object) -> None:
    close_fn = getattr(clip, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except Exception:
            pass
