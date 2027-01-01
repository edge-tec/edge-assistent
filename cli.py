"""Headless CLI runner for manual execution and Linux VPS cron job automation."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date
from pathlib import Path

from src.config import PipelineConfig
from src.models import VideoFormat
from src.pipeline import VideoPipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("cli")


def _load_all_topics(topics_file: Path) -> list[str]:
    """Read all non-empty, non-comment topics from a file."""
    if not topics_file.exists():
        raise FileNotFoundError(f"Topics file not found: {topics_file}")
    lines = [
        line.strip()
        for line in topics_file.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not lines:
        raise ValueError(f"No usable topics found in {topics_file}")
    return lines


def _select_topic_from_file(topics_file: Path) -> str:
    """Pick a deterministic daily topic from a newline-delimited topics file."""
    lines = _load_all_topics(topics_file)
    day_index = date.today().toordinal() % len(lines)
    chosen = lines[day_index]
    logger.info("Selected topic %d/%d from %s: %s", day_index + 1, len(lines), topics_file, chosen)
    return chosen


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Automated AI Video Pipeline CLI (Gemini + Pexels + MoviePy/FFmpeg)."
    )
    topic_group = parser.add_mutually_exclusive_group(required=True)
    topic_group.add_argument("--topic", type=str, help="Single topic prompt to generate a video for.")
    topic_group.add_argument(
        "--topics-file",
        type=Path,
        help="Path to a text file with one topic per line (auto-rotates daily for cron jobs).",
    )
    parser.add_argument(
        "--format",
        choices=["short", "long"],
        default=os.getenv("VIDEO_FORMAT") or "short",
        help="Video format: 'short' (9:16) or 'long' (16:9). Default: short.",
    )
    parser.add_argument(
        "--language",
        type=str,
        default=None,
        help="Script & narration language (e.g., Bangla, English). Default: Bangla.",
    )
    parser.add_argument(
        "--style",
        type=str,
        default=None,
        help="Content tone/style preset (Documentary, Storytelling / Horror, Tech Explainer, Motivational, News / Current Affairs).",
    )
    parser.add_argument(
        "--voice-speed",
        type=float,
        default=1.0,
        help="Voiceover playback speed (0.85 to 1.35). Default: 1.0.",
    )
    parser.add_argument(
        "--stock-provider",
        choices=["pixabay", "pexels"],
        default=None,
        help="Stock footage provider ('pixabay' or 'pexels'). Overrides STOCK_PROVIDER env var.",
    )
    parser.add_argument(
        "--voice-provider",
        choices=["cloned", "gemini", "edge"],
        default=None,
        help="Voiceover provider ('cloned', 'gemini', or 'edge'). Overrides VOICE_PROVIDER env var.",
    )
    parser.add_argument(
        "--cloned-voice",
        type=str,
        default=None,
        help="Saved cloned voice name or Gemini voice_id (automatically sets voice-provider=cloned).",
    )
    parser.add_argument(
        "--voice",
        type=str,
        default=None,
        help="Voice name (e.g., Kore for Gemini or en-US-AndrewNeural for Edge).",
    )
    parser.add_argument(
        "--no-subtitles",
        action="store_true",
        help="Disable subtitle generation and burn-in.",
    )
    parser.add_argument(
        "--subtitle-style",
        choices=["viral", "classic"],
        default="viral",
        help="Subtitle style: 'viral' (word-by-word ASS) or 'classic' (bottom SRT). Default: viral.",
    )
    parser.add_argument(
        "--ai-visuals",
        choices=["fallback", "always", "off"],
        default="fallback",
        help="AI image + Ken Burns mode: 'fallback', 'always', or 'off'. Default: fallback.",
    )
    parser.add_argument("--bgm", type=Path, default=None, help="Optional background music audio file.")
    parser.add_argument("--bgm-volume", type=float, default=0.22, help="BGM volume (0.05-0.60). Default: 0.22.")
    parser.add_argument("--no-ducking", action="store_true", help="Disable BGM auto-ducking.")
    parser.add_argument("--watermark", type=Path, default=None, help="Optional channel logo/watermark image.")
    parser.add_argument(
        "--watermark-position",
        choices=["top-right", "top-left", "bottom-right", "bottom-left"],
        default="top-right",
    )
    parser.add_argument("--no-transitions", action="store_true", help="Disable smooth fade transitions.")
    parser.add_argument(
        "--batch",
        action="store_true",
        help="When used with --topics-file, generate videos for ALL topics in the file sequentially.",
    )
    parser.add_argument(
        "--send-telegram",
        action="store_true",
        help="Send rendered video(s) to Telegram using TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.",
    )
    parser.add_argument(
        "--webhook-url",
        type=str,
        default=None,
        help="Optional webhook URL (Zapier/n8n/Make) to notify upon video completion.",
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        help="Keep temporary per-scene audio and video files.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory where rendered videos and scripts are saved.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    config = PipelineConfig()
    if args.language:
        config.language = args.language
        config.subtitle_font = "Noto Sans Bengali" if args.language.lower() == "bangla" else "Arial"
    if args.style:
        config.content_style = args.style
    config.voice_speed = args.voice_speed
    if args.stock_provider:
        config.stock_provider = args.stock_provider
    if args.voice_provider:
        config.voice_provider = args.voice_provider
    if args.cloned_voice:
        from src.voice_cloner import VoiceCloneManager

        manager = VoiceCloneManager(config.voices_dir)
        profile = manager.get_by_name_or_id(args.cloned_voice)
        config.voice_provider = "cloned"
        config.cloned_voice_id = profile.voice_id if profile else args.cloned_voice
    elif config.voice_provider == "cloned" and not config.cloned_voice_id:
        from src.voice_cloner import VoiceCloneManager

        default_profile = VoiceCloneManager(config.voices_dir).get_default_profile()
        if default_profile:
            config.cloned_voice_id = default_profile.voice_id
    if args.voice:
        if config.voice_provider == "gemini":
            config.gemini_voice = args.voice
        else:
            config.edge_voice = args.voice
    if args.no_subtitles:
        config.burn_subtitles = False
    config.subtitle_style = args.subtitle_style
    config.ai_visuals_mode = args.ai_visuals
    if args.bgm:
        config.bgm_path = args.bgm
    config.bgm_volume = args.bgm_volume
    if args.no_ducking:
        config.bgm_ducking = False
    if args.watermark:
        config.watermark_path = args.watermark
    config.watermark_position = args.watermark_position
    if args.no_transitions:
        config.enable_transitions = False
    if args.send_telegram:
        config.auto_send_telegram = True
    if args.webhook_url:
        config.webhook_url = args.webhook_url
    if args.keep_temp:
        config.keep_temp_files = True
    if args.output_dir:
        config.output_dir = args.output_dir

    try:
        if args.topic:
            topics = [args.topic]
        elif args.batch:
            topics = _load_all_topics(args.topics_file)
        else:
            topics = [_select_topic_from_file(args.topics_file)]

        pipeline = VideoPipeline(config)
        failures = 0
        for idx, topic in enumerate(topics, start=1):
            logger.info("=== Running topic %d/%d: %s ===", idx, len(topics), topic)
            try:
                result = pipeline.run(
                    topic=topic,
                    video_format=VideoFormat(args.format),
                )
                logger.info("SUCCESS: Video saved to %s (%.1fs)", result.video_path, result.total_duration)
                if result.warnings:
                    for warn in result.warnings:
                        logger.warning("Run warning: %s", warn)
            except Exception as exc:
                failures += 1
                logger.exception("Failed on topic '%s': %s", topic, exc)

        return 0 if failures == 0 else 1
    except Exception as exc:
        logger.exception("Pipeline failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
