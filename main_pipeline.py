"""End-to-end daily automation runner for the Autonomous Self-Learning AI Video & Growth Engine."""

from __future__ import annotations

from dataclasses import replace
import argparse
import logging
import sys
from datetime import datetime
from typing import Any, Callable
from pathlib import Path

from config.settings import Settings, setup_logging
from database.db import VideoBrainDB
from modules.analytics_fetcher import AnalyticsFetcher
from modules.community_bot import CommunityBot
from modules.feedback_loop import FeedbackLoop
from modules.video_providers import VideoBrain
from modules.media_engine import MediaEngine, MissingVisuals
from modules.publisher import PlatformPublisher
from modules.script_generator import GeneratedScript, ScriptGenerator
from modules.video_checks import VideoLibrary
from modules.topic_hunter import TopicHunter

logger = logging.getLogger("main_pipeline")


def run_from_script(
    script: GeneratedScript,
    topic: str,
    settings: Settings | None = None,
    matched_suggestion_id: int | None = None,
    before_publish: Callable[[Path], None] | None = None,
    resume_dir: Path | None = None,
) -> dict[str, Any]:
    """Render and publish a video directly from a reviewed/edited GeneratedScript."""
    cfg = settings or Settings()
    setup_logging(cfg)
    db = VideoBrainDB(cfg.db_path)

    run_dir = resume_dir or cfg.output_dir / f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{script.format}"
    media = MediaEngine(cfg)
    try:
        rendered = media.render(script=script, run_dir=run_dir,require_visuals=bool(resume_dir))
    except MissingVisuals as exc:
        exc.script, exc.topic = script, topic
        raise

    report = VideoLibrary(cfg).details(rendered.video_path.relative_to(cfg.output_dir).as_posix())
    holds = list(report["blockers"])
    if report["exact"] or report["near"] or report["published"]:
        holds.append("Possible repeat upload. Review the Video Calendar.")
    if report["sources"].get("music") and not report["evidence"]:
        holds.append("Check soundtrack usage rights before publishing.")
    if before_publish:
        before_publish(rendered.video_path)
    if holds:
        logger.warning("Held locally for video review: %s",holds)
    publisher = PlatformPublisher(replace(cfg,dry_run=True) if holds else cfg, db)
    published_records = publisher.publish_all(script=script, topic=topic, video_path=rendered.video_path)

    if not holds and not cfg.dry_run:
        for item in published_records:
            platform = item["platform"]
            if platform in ("youtube","facebook"):
                target = cfg.youtube_channel_id if platform=="youtube" else cfg.fb_page_id
                if target:
                    VideoLibrary(cfg).delivery(item["db_id"],"default",target,report["sha"])
        pending = publisher.destinations() - {item["platform"] for item in published_records}
        if pending:
            holds.append("Delivery unconfirmed: " + ", ".join(sorted(pending)) +
                         ". Check those destinations before retrying. Local MP4 retained.")
    if matched_suggestion_id and not holds:
        db.update_suggestion_status(matched_suggestion_id, "used")

    return {
        "dry_run": cfg.dry_run,
        "format": script.format,
        "topic": topic,
        "title": script.title,
        "video_path": str(rendered.video_path),
        "subtitle_path": str(rendered.subtitle_path),
        "duration_sec": round(rendered.duration_sec, 1),
        "published": published_records,
        "quality_score":report["score"],"review":holds,
        "script": script,
    }


def run_daily_pipeline(
    video_format: str = "short",
    manual_topic: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Execute the full closed-loop daily workflow."""
    cfg = settings or Settings()
    setup_logging(cfg)
    db = VideoBrainDB(cfg.db_path)
    brain = VideoBrain(cfg)

    analytics = AnalyticsFetcher(cfg, db)
    snapshots_added = analytics.fetch_due_snapshots()

    feedback = FeedbackLoop(cfg, db, brain)
    new_learnings = feedback.run()

    bot = CommunityBot(cfg, db, brain)
    yt_interactions = bot.poll_youtube_comments()

    matched_suggestion_id: int | None = None
    if manual_topic:
        chosen_topic = manual_topic.strip()
    else:
        hunter = TopicHunter(cfg, db, brain)
        hunt_report = hunter.hunt_daily_topic(video_format=video_format)
        chosen_topic = hunt_report.selected_topic
        matched_suggestion_id = hunt_report.selected_suggestion_id

    script_gen = ScriptGenerator(cfg, db, brain)
    script = script_gen.generate(topic=chosen_topic, video_format=video_format)

    render_out = run_from_script(
        script=script,
        topic=chosen_topic,
        settings=cfg,
        matched_suggestion_id=matched_suggestion_id,
    )
    render_out["analytics_snapshots_added"] = snapshots_added
    render_out["new_learnings_created"] = len(new_learnings)
    render_out["youtube_comments_processed"] = len(yt_interactions)
    logger.info("Daily pipeline complete: %s", {k: v for k, v in render_out.items() if k != "script"})
    return render_out


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Autonomous Self-Learning AI Video & Growth Engine Runner.")
    parser.add_argument(
        "--mode",
        choices=["daily", "analytics", "community"],
        default="daily",
        help="'daily': full end-to-end cycle; 'analytics': fetch metrics + feedback loop; 'community': poll YT comments.",
    )
    parser.add_argument("--queue",action="store_true",help="Queue a production job for worker.py")
    parser.add_argument("--format", choices=["short", "long"], default="short")
    parser.add_argument("--topic", type=str, default=None, help="Optional manual topic override.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg = Settings()
    setup_logging(cfg)

    from modules.operations import Ops
    ops = Ops(cfg)
    try:
        if args.mode == "daily" and args.queue:
            from dataclasses import replace
            job = Ops(replace(cfg,video_profile=args.format)).enqueue_video(args.topic or "",args.format)
            logger.info("Queued video job %s",job)
            return 0
        if args.mode == "analytics":
            db = VideoBrainDB(cfg.db_path)
            brain = VideoBrain(cfg)
            AnalyticsFetcher(cfg, db).fetch_due_snapshots()
            FeedbackLoop(cfg, db, brain).run()
            ops.activity("analytics","completed")
            return 0

        if args.mode == "community":
            db = VideoBrainDB(cfg.db_path)
            brain = VideoBrain(cfg)
            CommunityBot(cfg, db, brain).poll_youtube_comments()
            ops.activity("community","completed")
            return 0

        summary = run_daily_pipeline(video_format=args.format, manual_topic=args.topic, settings=cfg)
        ops.activity("daily","review" if summary.get("review") else "completed",file=summary.get("video_path",""))
        return 0
    except Exception as exc:
        ops.activity(args.mode,"failed",error=type(exc).__name__)
        logger.exception("Pipeline execution failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
