"""Standalone Friday Night Cron Runner for Weekly Executive Report (PDF + Bangla Voice Note -> Telegram)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings, setup_logging
from modules.weekly_report import WeeklyReportEngine


def main() -> None:
    settings = Settings()
    setup_logging(settings)
    logger = logging.getLogger("scripts.send_weekly_report")
    engine = WeeklyReportEngine(settings=settings)
    report = engine.generate_weekly_report(days=7, send_telegram=True)
    logger.info(
        "Weekly report complete: pdf=%s | telegram=%s",
        report.get("pdf_filename"),
        (report.get("telegram_result") or {}).get("status"),
    )


if __name__ == "__main__":
    main()
