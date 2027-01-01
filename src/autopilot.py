"""Full Closed-Loop Autonomous Viral Growth & Video Autopilot Orchestrator."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.analytics_engine import AnalyticsAuditor
from src.autopilot_store import AutopilotStore, PerformanceAudit, TrendHuntResult
from src.community_agent import CommunityAgent
from src.config import PipelineConfig
from src.models import PipelineResult, ProgressCallback, VideoFormat
from src.pipeline import VideoPipeline
from src.trend_hunter import ViralTrendHunter

logger = logging.getLogger(__name__)


@dataclass
class AutopilotSettings:
    """Configuration for the autonomous growth loop."""

    niche: str = field(default_factory=lambda: os.getenv("CHANNEL_NICHE", "Bangla Tech, AI & Documentary"))
    region: str = field(default_factory=lambda: os.getenv("TREND_REGION", "BD"))
    youtube_api_key: str = field(default_factory=lambda: os.getenv("YOUTUBE_API_KEY", "").strip())
    youtube_channel_id: str = field(default_factory=lambda: os.getenv("YOUTUBE_CHANNEL_ID", "").strip())
    fb_page_id: str = field(default_factory=lambda: os.getenv("FB_PAGE_ID", "").strip())
    fb_access_token: str = field(default_factory=lambda: os.getenv("FB_PAGE_ACCESS_TOKEN", "").strip())
    live_reply: bool = field(
        default_factory=lambda: os.getenv("AUTOPILOT_LIVE_REPLY", "false").lower() in ("1", "true", "yes")
    )
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("AUTOPILOT_DATA_DIR", "autopilot_data")))


class AutonomousGrowthEngine:
    """
    Runs the closed-loop autonomous cycle:
    Analytics Audit -> Comment/Message Replies & Suggestion Mining ->
    Viral Trend Hunting -> Self-Improved Video Production -> Auto-Delivery.
    """

    def __init__(self, pipeline_config: PipelineConfig, settings: AutopilotSettings) -> None:
        self.pipeline_config = pipeline_config
        self.settings = settings
        self.store = AutopilotStore(settings.data_dir)

        # Keep niche saved in persistent memory
        mem = self.store.load_memory()
        if settings.niche.strip():
            mem["niche"] = settings.niche.strip()
            self.store.save_memory(mem)

        self.trend_hunter = ViralTrendHunter(
            gemini_api_key=pipeline_config.gemini_api_key,
            store=self.store,
            model=pipeline_config.gemini_model,
            youtube_api_key=settings.youtube_api_key,
        )
        self.auditor = AnalyticsAuditor(
            gemini_api_key=pipeline_config.gemini_api_key,
            store=self.store,
            model=pipeline_config.gemini_model,
            youtube_api_key=settings.youtube_api_key,
            youtube_channel_id=settings.youtube_channel_id,
            fb_page_id=settings.fb_page_id,
            fb_access_token=settings.fb_access_token,
        )
        self.community = CommunityAgent(
            gemini_api_key=pipeline_config.gemini_api_key,
            store=self.store,
            model=pipeline_config.gemini_model,
            youtube_api_key=settings.youtube_api_key,
            youtube_channel_id=settings.youtube_channel_id,
            fb_page_id=settings.fb_page_id,
            fb_access_token=settings.fb_access_token,
        )

    def run_analytics_audit(self) -> tuple[list[Any], PerformanceAudit]:
        metrics = self.auditor.collect_metrics()
        audit = self.auditor.audit_and_learn(
            metrics=metrics,
            niche=self.settings.niche,
            language=self.pipeline_config.language,
        )
        return metrics, audit

    def run_community_cycle(self, manual_comments: list[str] | None = None) -> dict[str, Any]:
        return self.community.sync_and_respond(
            niche=self.settings.niche,
            live_reply=self.settings.live_reply,
            manual_comments=manual_comments,
        )

    def hunt_viral_topics(self, preferred_format: str = "short") -> TrendHuntResult:
        return self.trend_hunter.hunt(
            niche=self.settings.niche,
            language=self.pipeline_config.language,
            region=self.settings.region,
            preferred_format=preferred_format,
        )

    def run_daily_cycle(
        self,
        preferred_format: VideoFormat = VideoFormat.SHORT,
        progress_cb: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        """Execute the full hands-free daily autopilot workflow."""
        notify = progress_cb or (lambda stage, pct, msg: logger.info("[%s %.0f%%] %s", stage, pct * 100, msg))

        # 1. Analytics Audit & Self-Learning
        notify("audit", 0.05, "Analyzing recent YouTube & Facebook video performance...")
        metrics, audit = self.run_analytics_audit()
        notify("audit", 0.14, f"Audited {len(metrics)} published videos and updated AI learning memory.")

        # 2. Community Sync (Comments, Messages, Viewer Suggestions)
        notify("community", 0.18, "Checking new comments, messages & capturing viewer suggestions...")
        community_summary = self.run_community_cycle()
        notify(
            "community",
            0.25,
            f"Processed {community_summary['processed']} viewer interactions "
            f"({community_summary['suggestions_accepted']} accepted suggestions).",
        )

        # 3. Viral Trend Hunting & Topic Selection
        notify("trends", 0.30, f"Hunting daily viral trends for '{self.settings.niche}' ({self.settings.region})...")
        trend_result = self.hunt_viral_topics(preferred_format=preferred_format.value)
        chosen_topic = trend_result.selected_topic
        top_score = trend_result.candidates[0].viral_score if trend_result.candidates else 0
        notify("trends", 0.38, f"Selected #1 viral topic (Score {top_score}/100): {chosen_topic}")

        # Mark matching viewer suggestion as used if chosen
        for sug in self.store.get_pending_topic_suggestions():
            s_text = sug.get("suggestion_summary", "").lower()
            if s_text and (s_text in chosen_topic.lower() or chosen_topic.lower() in s_text):
                self.store.mark_suggestion_used(sug["suggestion_summary"])

        # 4. Self-Improved Video Generation
        memory_context = self.store.build_prompt_context()

        def _scaled_cb(stage: str, pct: float, msg: str) -> None:
            notify(stage, 0.40 + (0.58 * pct), msg)

        pipeline = VideoPipeline(self.pipeline_config)
        video_result: PipelineResult = pipeline.run(
            topic=chosen_topic,
            video_format=preferred_format,
            progress_cb=_scaled_cb,
            memory_context=memory_context,
        )

        # 5. Persist Daily Report
        report = {
            "niche": self.settings.niche,
            "selected_topic": chosen_topic,
            "viral_score": top_score,
            "video_title": video_result.script.title,
            "video_path": str(video_result.video_path),
            "duration_sec": round(video_result.total_duration, 1),
            "metrics_audited": len(metrics),
            "audit_summary": audit.summary,
            "community_processed": community_summary["processed"],
            "suggestions_accepted": community_summary["suggestions_accepted"],
        }
        self.store.append_report(report)
        notify("done", 1.0, f"Autopilot daily cycle complete! Video: {video_result.video_path.name}")

        return {
            "metrics": metrics,
            "audit": audit,
            "community": community_summary,
            "trends": trend_result,
            "video_result": video_result,
            "report": report,
        }
