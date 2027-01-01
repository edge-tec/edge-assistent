"""Headless CLI for the Autonomous Viral Growth Autopilot (Daily + Real-time Community Cron)."""

from __future__ import annotations

import argparse
import logging
import os
import sys

from src.autopilot import AutonomousGrowthEngine, AutopilotSettings
from src.config import PipelineConfig
from src.models import VideoFormat
from src.voice_cloner import VoiceCloneManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("autopilot_cli")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Autonomous AI Viral Video & Community Autopilot CLI.")
    parser.add_argument(
        "--mode",
        choices=["daily", "community", "audit", "trends"],
        default="daily",
        help=(
            "'daily': full cycle (audit + community + trend hunt + video build + publish); "
            "'community': check/reply comments & messages + mine suggestions (run every 15 min); "
            "'audit': run YT/FB performance audit only; "
            "'trends': hunt & print top 5 viral topics."
        ),
    )
    parser.add_argument("--niche", type=str, default=None, help="Channel niche (overrides CHANNEL_NICHE).")
    parser.add_argument("--format", choices=["short", "long"], default=os.getenv("VIDEO_FORMAT") or "short")
    parser.add_argument("--live-reply", action="store_true", help="Actually post replies to Facebook comments/messages.")
    parser.add_argument("--send-telegram", action="store_true", help="Auto-send rendered video to Telegram.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    p_cfg = PipelineConfig()
    if args.send_telegram:
        p_cfg.auto_send_telegram = True
    # Auto-load saved default cloned voice if voice_provider == 'cloned'
    if p_cfg.voice_provider == "cloned" and not p_cfg.cloned_voice_id:
        default_profile = VoiceCloneManager(p_cfg.voices_dir).get_default_profile()
        if default_profile:
            p_cfg.cloned_voice_id = default_profile.voice_id

    a_cfg = AutopilotSettings()
    if args.niche:
        a_cfg.niche = args.niche
    if args.live_reply:
        a_cfg.live_reply = True

    try:
        engine = AutonomousGrowthEngine(p_cfg, a_cfg)

        if args.mode == "community":
            res = engine.run_community_cycle()
            logger.info(
                "Community cycle done: processed=%d, replied_live=%d, suggestions_accepted=%d",
                res["processed"],
                res["replied_live"],
                res["suggestions_accepted"],
            )
            return 0

        if args.mode == "audit":
            metrics, audit = engine.run_analytics_audit()
            logger.info("Audited %d videos. Summary: %s", len(metrics), audit.summary)
            return 0

        if args.mode == "trends":
            trends = engine.hunt_viral_topics(preferred_format=args.format)
            logger.info("Selected #1 topic: %s", trends.selected_topic)
            for c in trends.candidates:
                logger.info("  [%d/100] (%s) %s", c.viral_score, c.target_platform, c.topic)
            return 0

        # Full daily autopilot cycle
        out = engine.run_daily_cycle(preferred_format=VideoFormat(args.format))
        logger.info("AUTOPILOT SUCCESS: %s", out["report"])
        return 0
    except Exception as exc:
        logger.exception("Autopilot failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
