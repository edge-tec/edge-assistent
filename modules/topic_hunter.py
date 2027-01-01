"""Daily viral topic hunter combining pytrends, YouTube Data API, and pending viewer suggestions."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from modules.niche_research import search_args
from typing import Any

import requests
from pydantic import BaseModel, Field

from config.settings import Settings
from database.db import VideoBrainDB
from modules.gemini_client import GeminiBrain

logger = logging.getLogger(__name__)


class TopicCandidate(BaseModel):
    """A scored viral video topic candidate."""

    topic: str = Field(..., description="Specific, high-CTR video topic.")
    source: str = Field(..., description="Origin: pytrends, youtube_trending, viewer_suggestion, or ai_synthesis.")
    viral_score: int = Field(..., ge=0, le=100)
    hook_idea: str = Field(..., description="Punchy 3-second opening hook.")
    rationale: str = Field(..., description="Why this topic will drive high CTR, retention, and shares.")
    matched_suggestion_id: int | None = Field(
        default=None,
        description="ID of the viewer_suggestions row if derived from a viewer request, else null.",
    )


class TopicHuntReport(BaseModel):
    """Structured output returned by Gemini when ranking daily topics."""

    selected_topic: str
    selected_suggestion_id: int | None = None
    candidates: list[TopicCandidate] = Field(default_factory=list)


class TopicHunter:
    """Autonomously discovers and ranks viral video topics for the configured channel niche."""

    def __init__(self, settings: Settings, db: VideoBrainDB, brain: GeminiBrain) -> None:
        self._settings = settings
        self._db = db
        self._brain = brain

    def hunt_daily_topic(self, video_format: str = "short") -> TopicHuntReport:
        """Gather live signals (pytrends + YouTube + viewer_suggestions) and pick the #1 topic."""
        pytrend_topics = self._fetch_pytrends()
        yt_topics = self._fetch_youtube_niche_trends()
        pending_suggestions = self._db.get_pending_suggestions(limit=10)
        active_rules = self._db.get_active_learnings(limit=5)

        sug_text = "\n".join(
            f"- [id={s['id']} priority={s['priority_score']}] {s['extracted_topic']} (raw: {s['raw_comment'][:100]})"
            for s in pending_suggestions
        ) or "(none pending)"

        rules_text = "\n".join(f"- [{r['performance_tag']}] {r['actionable_rule']}" for r in active_rules) or "(none yet)"

        prompt = (
            f"Channel Niche: {self._settings.channel_niche}\n"
            f"Language: {self._settings.content_language}\n"
            f"Region: {self._settings.trend_region}\n"
            f"Target Video Format: {video_format}\n\n"
            f"Google Trends (pytrends): {pytrend_topics[:15] or ['(unavailable)']}\n"
            f"YouTube Trending / Niche Signals: {yt_topics[:12] or ['(unavailable)']}\n"
            f"Pending Viewer Suggestions:\n{sug_text}\n\n"
            f"Active Channel Learnings:\n{rules_text}\n\n"
            f"Task:\n"
            f"1. Propose 5 high-potential viral video topics tailored for YouTube and Facebook.\n"
            f"2. Prioritize high-priority viewer suggestions if they fit the niche and viral criteria.\n"
            f"3. Score each 0-100 on viral_score (CTR + retention + shareability).\n"
            f"4. Write topic, hook_idea, and rationale in {self._settings.content_language}.\n"
            f"5. Set selected_topic to the #1 highest-scoring candidate (and selected_suggestion_id if it came from a suggestion).\n"
        )

        report = self._brain.generate_structured(
            prompt=prompt,
            schema=TopicHuntReport,
            system_instruction="You are an elite YouTube & Facebook viral content strategist.",
            temperature=0.8,
        )
        report.candidates.sort(key=lambda c: c.viral_score, reverse=True)
        if report.candidates and not report.selected_topic:
            report.selected_topic = report.candidates[0].topic
        logger.info("TopicHunter selected: '%s' (%d candidates).", report.selected_topic, len(report.candidates))
        return report

    def _fetch_pytrends(self) -> list[str]:
        """Query Google Trends via pytrends with graceful fallback on rate limits or network errors."""
        try:
            from pytrends.request import TrendReq

            region_map = {
                "US": "united_states",
                "BD": "bangladesh",
                "IN": "india",
                "GB": "united_kingdom",
            }
            pn = region_map.get(self._settings.trend_region, "united_states")
            pytrends = TrendReq(hl="en-US", tz=0, timeout=(8, 15))
            df = pytrends.trending_searches(pn=pn)
            if df is not None and not df.empty:
                return [str(val).strip() for val in df[0].tolist()[:15] if str(val).strip()]
        except Exception as exc:
            logger.warning("pytrends fetch skipped/failed: %s", exc)
        return []

    def _fetch_youtube_niche_trends(self) -> list[str]:
        """Fetch trending videos or niche-relevant popular uploads via YouTube Data API v3."""
        if not self._settings.youtube_api_key:
            return []
        try:
            resp = requests.get(
                "https://www.googleapis.com/youtube/v3/search",
                params=search_args(self._settings.channel_niche,self._settings.trend_region,
                                   self._settings.content_language,30,datetime.now(timezone.utc)),
                headers={"X-Goog-Api-Key":self._settings.youtube_api_key},
                timeout=12,
            )
            resp.raise_for_status()
            items: list[dict[str, Any]] = resp.json().get("items", [])
            return [it["snippet"]["title"] for it in items if it.get("snippet", {}).get("title")]
        except Exception as exc:
            logger.warning("YouTube niche trend search failed (%s)", type(exc).__name__)
            return []
