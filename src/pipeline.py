"""End-to-end automated AI video generation pipeline orchestrator."""

from __future__ import annotations

import logging
import re
import shutil
from datetime import datetime
from pathlib import Path

from src.ai_visuals import AIImageGenerator
from src.config import FORMAT_SPECS, PipelineConfig
from src.models import PipelineResult, ProgressCallback, SceneAsset, VideoFormat, VideoScript
from src.publisher import notify_webhook, send_to_telegram
from src.script_generator import ScriptGenerator
from src.stock_fetcher import StockFootageFetcher
from src.subtitles import generate_srt, generate_viral_ass
from src.video_assembler import VideoAssembler
from src.voiceover import VoiceoverGenerator

logger = logging.getLogger(__name__)


def _slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text.lower()).strip("_")
    return (slug[:max_len] or "video").strip("_")


class VideoPipeline:
    """Coordinates script generation, stock footage, voiceover, subtitles, and rendering."""

    def __init__(self, config: PipelineConfig) -> None:
        self._config = config
        self._config.validate()

        self._script_gen = ScriptGenerator(
            api_key=config.gemini_api_key,
            model=config.gemini_model,
        )
        self._stock_fetcher = StockFootageFetcher(
            api_key=config.active_stock_api_key,
            provider=config.stock_provider,
            timeout=config.request_timeout,
        )
        self._voiceover = VoiceoverGenerator(
            gemini_api_key=config.gemini_api_key,
            provider=config.voice_provider,
            gemini_tts_model=config.gemini_tts_model,
            gemini_voice=config.gemini_voice,
            cloned_voice_id=config.cloned_voice_id,
            edge_voice=config.edge_voice,
            speed=config.voice_speed,
        )
        self._ai_images = AIImageGenerator(
            api_key=config.gemini_api_key,
            model=config.gemini_image_model,
        )
        self._assembler = VideoAssembler()

    def generate_script_only(
        self,
        topic: str,
        video_format: VideoFormat = VideoFormat.SHORT,
        memory_context: str = "",
    ) -> VideoScript:
        """Step 1 only: Generate editable script + SEO pack without rendering video."""
        return self._script_gen.generate(
            topic=topic,
            video_format=video_format,
            language=self._config.language,
            content_style=self._config.content_style,
            memory_context=memory_context,
        )

    def run(
        self,
        topic: str,
        video_format: VideoFormat = VideoFormat.SHORT,
        progress_cb: ProgressCallback | None = None,
        memory_context: str = "",
    ) -> PipelineResult:
        """Execute the full automated video creation pipeline for a topic."""
        notify = progress_cb or (lambda stage, pct, msg: logger.info("[%s %.0f%%] %s", stage, pct * 100, msg))
        notify(
            "script",
            0.05,
            f"Generating {self._config.language} {self._config.content_style} "
            f"{video_format.value}-form script with {self._config.gemini_model}...",
        )
        script = self.generate_script_only(
            topic=topic,
            video_format=video_format,
            memory_context=memory_context,
        )
        return self.run_from_script(script=script, progress_cb=progress_cb)

    def run_from_script(
        self,
        script: VideoScript,
        progress_cb: ProgressCallback | None = None,
    ) -> PipelineResult:
        """Execute voiceover, visuals, subtitles, and assembly from an existing/edited VideoScript."""
        notify = progress_cb or (lambda stage, pct, msg: logger.info("[%s %.0f%%] %s", stage, pct * 100, msg))
        warnings: list[str] = []
        video_format = script.video_format

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_id = f"{timestamp}_{video_format.value}_{_slugify(script.title)}"
        run_dir = Path(self._config.output_dir) / run_id
        temp_dir = run_dir / "temp"
        run_dir.mkdir(parents=True, exist_ok=True)
        temp_dir.mkdir(parents=True, exist_ok=True)

        format_spec = FORMAT_SPECS[video_format.value]
        self._stock_fetcher.reset_history()

        script_json_path = run_dir / "script.json"
        script_json_path.write_text(script.model_dump_json(indent=2), encoding="utf-8")
        notify("script", 0.20, f"Script ready: '{script.title}' ({len(script.scenes)} scenes).")

        # 2 & 3. Voiceover + Stock Footage per scene
        scene_assets: list[SceneAsset] = []
        total_scenes = len(script.scenes)

        for idx, scene in enumerate(script.scenes, start=1):
            base_pct = 0.20 + (0.55 * (idx - 1) / max(1, total_scenes))
            notify(
                "assets",
                base_pct,
                f"Scene {idx}/{total_scenes} ({scene.section}): generating voiceover...",
            )
            audio_stem = temp_dir / f"scene_{scene.scene_number:02d}_audio"
            audio_path, duration = self._voiceover.synthesize(scene.narration, audio_stem)

            mid_pct = 0.20 + (0.55 * (idx - 0.5) / max(1, total_scenes))
            clip_dest = temp_dir / f"scene_{scene.scene_number:02d}_video.mp4"
            img_dest = temp_dir / f"scene_{scene.scene_number:02d}_ai.png"
            video_path: Path | None = None
            image_path: Path | None = None

            if self._config.ai_visuals_mode != "always":
                notify(
                    "assets",
                    mid_pct,
                    f"Scene {idx}/{total_scenes} ({scene.section}): fetching stock footage '{scene.visual_query}'...",
                )
                video_path = self._stock_fetcher.fetch_clip(
                    primary_query=scene.visual_query,
                    fallback_query=scene.fallback_query,
                    orientation=format_spec.orientation,
                    dest_path=clip_dest,
                )

            if video_path is None and self._config.ai_visuals_mode in ("fallback", "always"):
                notify(
                    "assets",
                    mid_pct,
                    f"Scene {idx}/{total_scenes} ({scene.section}): generating AI visual (Ken Burns)...",
                )
                image_path = self._ai_images.generate_scene_image(
                    visual_query=scene.visual_query,
                    narration=scene.narration,
                    orientation=format_spec.orientation,
                    dest_png=img_dest,
                )

            used_fallback = video_path is None and image_path is None
            if used_fallback:
                warnings.append(
                    f"Scene {scene.scene_number} ('{scene.visual_query}'): no stock clip or AI image; used backdrop."
                )

            scene_assets.append(
                SceneAsset(
                    scene=scene,
                    audio_path=audio_path,
                    audio_duration=duration,
                    video_path=video_path,
                    image_path=image_path,
                    used_fallback_visual=used_fallback,
                )
            )

        # 4. Subtitle Generation (SRT always saved; Viral ASS generated when viral style selected)
        subtitle_path: Path | None = None
        burn_sub_path: Path | None = None
        if self._config.burn_subtitles:
            notify("subtitles", 0.78, f"Generating synchronized {self._config.subtitle_style} subtitles...")
            max_chars = 34 if video_format == VideoFormat.SHORT else 52
            subtitle_path = generate_srt(
                scene_assets=scene_assets,
                output_path=run_dir / "subtitles.srt",
                max_chars_per_cue=max_chars,
            )
            if self._config.subtitle_style == "viral":
                burn_sub_path = generate_viral_ass(
                    scene_assets=scene_assets,
                    output_path=run_dir / "subtitles.ass",
                    width=format_spec.width,
                    height=format_spec.height,
                    font_name=self._config.subtitle_font,
                    position=self._config.subtitle_position,
                    highlight_color=self._config.subtitle_highlight_color,
                    words_per_group=3 if video_format == VideoFormat.SHORT else 4,
                )
            else:
                burn_sub_path = subtitle_path

        # 5. Video Assembly + Post-production (transitions, Ken Burns, watermark, BGM ducking, captions)
        notify("assembly", 0.82, "Assembling synchronized video with transitions, captions & audio mix...")
        final_video_path = run_dir / f"{_slugify(script.title)}.mp4"
        assembled_path, assembly_warnings = self._assembler.assemble(
            scene_assets=scene_assets,
            format_spec=format_spec,
            output_path=final_video_path,
            subtitle_path=burn_sub_path,
            burn_subtitles=self._config.burn_subtitles,
            subtitle_font=self._config.subtitle_font,
            enable_transitions=self._config.enable_transitions,
            transition_duration=self._config.transition_duration,
            bgm_path=self._config.bgm_path,
            bgm_volume=self._config.bgm_volume,
            bgm_ducking=self._config.bgm_ducking,
            watermark_path=self._config.watermark_path,
            watermark_position=self._config.watermark_position,
            watermark_opacity=self._config.watermark_opacity,
            temp_dir=temp_dir,
        )
        warnings.extend(assembly_warnings)

        if not self._config.keep_temp_files:
            shutil.rmtree(temp_dir, ignore_errors=True)

        total_duration = sum(a.audio_duration for a in scene_assets)

        result = PipelineResult(
            run_id=run_id,
            script=script,
            video_path=assembled_path,
            subtitle_path=subtitle_path,
            script_json_path=script_json_path,
            total_duration=total_duration,
            warnings=warnings,
        )

        # 6. Optional Auto-Publishing (Telegram Bot + Automation Webhook)
        if self._config.auto_send_telegram and self._config.telegram_bot_token and self._config.telegram_chat_id:
            notify("publish", 0.96, "Sending rendered video to Telegram...")
            ok, msg = send_to_telegram(
                bot_token=self._config.telegram_bot_token,
                chat_id=self._config.telegram_chat_id,
                result=result,
            )
            if not ok:
                result.warnings.append(msg)

        if self._config.webhook_url:
            notify("publish", 0.98, "Triggering automation webhook...")
            ok, msg = notify_webhook(self._config.webhook_url, result)
            if not ok:
                result.warnings.append(msg)

        notify("done", 1.0, f"Video complete ({total_duration:.1f}s) -> {assembled_path.name}")
        return result
