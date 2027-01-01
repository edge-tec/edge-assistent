"""Platform-aware Self-Learning Feedback Loop diagnosing WIN vs FAIL videos and injecting active rules."""

from __future__ import annotations

import logging
from typing import Literal

from pydantic import BaseModel, Field

from config.settings import Settings
from database.db import VideoBrainDB
from modules.gemini_client import GeminiBrain
from modules.script_generator import GeneratedScript, ScriptGenerator

logger = logging.getLogger(__name__)


class VideoDiagnosis(BaseModel):
    """Structured Gemini diagnosis persisted to ai_learnings."""

    performance_tag: Literal["WIN", "FAIL"] = Field(..., description="'WIN' or 'FAIL'.")
    root_cause: str = Field(..., min_length=10, description="Concise diagnosis of why the video won or failed.")
    actionable_rule: str = Field(
        ...,
        min_length=10,
        description="One strict, concrete rule to inject into future video script prompts.",
    )


FACEBOOK_DIAGNOSTIC_RULES = """
Platform-Specific Diagnostic Framework (FACEBOOK):
- High impressions + Low CTR (< 4.0%) -> Weak Title / Thumbnail packaging. Classify as FAIL and give a strict rule to improve curiosity-gap title framing and thumbnail hook.
- Good CTR (>= 4.0%) + Low Retention (< 40.0%) -> Weak opening 3-second hook or slow pacing. Classify as FAIL and give a strict rule to tighten the opening hook and cut filler.
- High Retention (>= 50.0%) + Strong Shares/Engagement -> Winning formula. Classify as WIN and give a strict rule to replicate the winning hook/structure.
""".strip()

YOUTUBE_DIAGNOSTIC_RULES = """
Platform-Specific Diagnostic Framework (YOUTUBE):
Note: Public YouTube Analytics API v2 does not expose impressions/CTR (they default to 0), so DO NOT judge CTR.
Rely strictly on views, retention_percent, and engagement_ratio ((likes + comments + shares) / views * 100):
- Low Retention (< 40.0%) -> Weak opening 3-second hook or slow mid-video pacing. Classify as FAIL and produce a strict rule to strengthen the opening hook and pacing.
- High Retention (>= 50.0%) AND strong engagement_ratio (>= 3.5%) -> Winning formula. Classify as WIN and produce a strict rule to replicate what worked.
- Moderate retention with very low engagement_ratio (< 1.5%) -> Weak emotional payoff or CTA. Classify as FAIL and give a strict rule to add a sharper comment/share trigger.
""".strip()


class FeedbackLoop:
    """Analyzes videos >= 24h old with analytics snapshots and writes WIN/FAIL rules into ai_learnings."""

    def __init__(self, settings: Settings, db: VideoBrainDB, brain: GeminiBrain) -> None:
        self._settings = settings
        self._db = db
        self._brain = brain

    def run(self, min_age_hours: int = 24) -> list[dict]:
        """Diagnose every unanalyzed video (published >= 24h ago) and save learnings to ai_learnings."""
        pending = self._db.get_unanalyzed_videos_with_latest_metrics(min_age_hours=min_age_hours)
        if not pending:
            logger.info("FeedbackLoop: no unanalyzed videos (>= %dh old) with snapshots found.", min_age_hours)
            return []

        created: list[dict] = []
        for row in pending:
            diagnosis = self.diagnose_single(row)
            learning_id = self._db.insert_learning(
                video_id=row["video_id"],
                performance_tag=diagnosis.performance_tag,
                root_cause=diagnosis.root_cause,
                actionable_rule=diagnosis.actionable_rule,
                is_active=True,
            )
            logger.info(
                "Saved ai_learning id=%d | video_id=%d (%s) | [%s] %s",
                learning_id,
                row["video_id"],
                row["platform"],
                diagnosis.performance_tag,
                diagnosis.actionable_rule,
            )
            created.append(
                {
                    "learning_id": learning_id,
                    "video_id": row["video_id"],
                    "platform": row["platform"],
                    "title": row["title"],
                    "performance_tag": diagnosis.performance_tag,
                    "root_cause": diagnosis.root_cause,
                    "actionable_rule": diagnosis.actionable_rule,
                }
            )
        return created

    def diagnose_single(self, metric_row: dict) -> VideoDiagnosis:
        """Apply platform-aware diagnostic logic via Gemini structured JSON output."""
        platform = str(metric_row.get("platform", "youtube")).lower()
        views = int(metric_row.get("views") or 0)
        likes = int(metric_row.get("likes") or 0)
        comments = int(metric_row.get("comments") or 0)
        shares = int(metric_row.get("shares") or 0)
        engagement_ratio = ((likes + comments + shares) / max(1, views)) * 100.0

        framework = FACEBOOK_DIAGNOSTIC_RULES if platform == "facebook" else YOUTUBE_DIAGNOSTIC_RULES

        prompt = (
            f"Channel Niche: {self._settings.channel_niche}\n"
            f"Platform: {platform.upper()} | Format: {metric_row['format']}\n"
            f"Topic: {metric_row['topic']}\n"
            f"Title: {metric_row['title']}\n"
            f"Opening Hook: {metric_row['hook_text']}\n\n"
            f"Performance Metrics:\n"
            f"- Impressions: {metric_row['impressions']:,}\n"
            f"- CTR: {metric_row['ctr']:.2f}%\n"
            f"- Views: {views:,}\n"
            f"- Avg View Duration: {metric_row['avg_view_duration_sec']:.1f}s\n"
            f"- Retention: {metric_row['retention_percent']:.2f}%\n"
            f"- Likes: {likes:,} | Comments: {comments:,} | Shares: {shares:,}\n"
            f"- Engagement Ratio: {engagement_ratio:.2f}%\n\n"
            f"{framework}\n\n"
            f"Return strict JSON with performance_tag ('WIN' or 'FAIL'), root_cause, and one strict actionable_rule."
        )
        return self._brain.generate_structured(
            prompt=prompt,
            schema=VideoDiagnosis,
            system_instruction="You are a senior YouTube & Facebook growth analytics engineer.",
            temperature=0.3,
        )


def get_active_rules(db: VideoBrainDB, limit: int = 10) -> list[str]:
    """Retrieve the latest `limit` active actionable rules from ai_learnings."""
    rows = db.get_active_learnings(limit=limit)
    return [f"[{r['performance_tag']}] {r['actionable_rule']}" for r in rows]


def generate_improved_script(
    topic: str,
    video_format: str = "short",
    settings: Settings | None = None,
    db: VideoBrainDB | None = None,
    brain: GeminiBrain | None = None,
) -> GeneratedScript:
    """
    Generate a new video script while automatically injecting the latest 10 active
    self-learning rules from `ai_learnings` into the Gemini system prompt.
    """
    cfg = settings or Settings()
    database = db or VideoBrainDB(cfg.db_path)
    gemini = brain or GeminiBrain(api_key=cfg.gemini_api_key, model=cfg.gemini_model, db_path=cfg.db_path)
    generator = ScriptGenerator(settings=cfg, db=database, brain=gemini)
    return generator.generate(topic=topic, video_format=video_format)
