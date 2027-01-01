"""Daily Live Analytics & Self-Learning Feedback Loop entry point.

Ubuntu Linux VPS Crontab (runs daily at midnight 00:00):
    0 0 * * * cd /opt/ai-growth-engine && /usr/bin/flock -n /tmp/daily_sync.lock /opt/ai-growth-engine/.venv/bin/python /opt/ai-growth-engine/run_daily_sync.py >> /opt/ai-growth-engine/logs/daily_sync.log 2>&1
"""

from __future__ import annotations

import logging
import sys

from config.settings import Settings, setup_logging
from database.db import VideoBrainDB
from modules.analytics_fetcher import AnalyticsFetcher
from modules.feedback_loop import FeedbackLoop, get_active_rules
from modules.gemini_client import GeminiBrain

logger = logging.getLogger("run_daily_sync")


def main() -> int:
    settings = Settings()
    setup_logging(settings)
    db = VideoBrainDB(settings.db_path)

    if not settings.gemini_api_key:
        logger.error("GEMINI_API_KEY is missing. Configure it in .env before running live sync.")
        return 1

    brain = GeminiBrain(api_key=settings.gemini_api_key, model=settings.gemini_model, db_path=settings.db_path)

    logger.info("Starting live 7-day analytics sync (YouTube Analytics v2 + Meta Graph v21.0)...")
    fetcher = AnalyticsFetcher(settings=settings, db=db)
    synced_count = fetcher.sync_recent_videos(days=7)
    logger.info("Synced %d recent video snapshot(s).", synced_count)

    feedback = FeedbackLoop(settings=settings, db=db, brain=brain)
    new_learnings = feedback.run(min_age_hours=24)
    logger.info("FeedbackLoop created %d new learning rule(s).", len(new_learnings))

    active_rules = get_active_rules(db, limit=10)
    logger.info("Active rules currently enforced in ai_learnings: %d", len(active_rules))
    for rule in active_rules:
        logger.info("  • %s", rule)

    return 0


if __name__ == "__main__":
    sys.exit(main())
