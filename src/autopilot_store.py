"""Persistent state & learning memory for the Autonomous Viral Autopilot system."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class ScoredTopic(BaseModel):
    """A candidate viral topic scored by Gemini for the channel's niche."""

    topic: str = Field(..., description="Concrete video topic title/angle.")
    source: str = Field(..., description="Where it came from (Google Trends, Viewer Suggestion, AI Trend).")
    viral_score: int = Field(..., ge=0, le=100, description="Predicted viral score 0-100.")
    target_platform: str = Field(..., description="Best platform: YouTube Shorts, YouTube Long, or Facebook Reels.")
    recommended_format: str = Field(..., description="'short' or 'long'.")
    hook_angle: str = Field(..., description="Opening 3-second hook idea to maximize retention.")
    why_viral: str = Field(..., description="Why this topic has high click/share/watch-time potential.")


class TrendHuntResult(BaseModel):
    """Structured list of scored viral topic candidates."""

    selected_topic: str = Field(..., description="The single #1 highest-potential topic to produce next.")
    candidates: list[ScoredTopic] = Field(default_factory=list, description="Top 5 scored candidates.")


class VideoMetric(BaseModel):
    """Normalized performance metrics for a published YouTube or Facebook video."""

    platform: str  # "youtube" | "facebook"
    video_id: str
    title: str
    published_at: str = ""
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0
    impressions: int = 0
    engagement_rate: float = 0.0  # (likes + comments + shares) / max(1, views) * 100


class PerformanceAudit(BaseModel):
    """AI root-cause analysis of what worked, what failed, and how to improve future videos."""

    summary: str = Field(..., description="Overall channel performance summary.")
    top_patterns: list[str] = Field(default_factory=list, description="Patterns driving top-performing videos.")
    failure_causes: list[str] = Field(
        default_factory=list,
        description="Specific reasons why underperforming videos got low views/engagement.",
    )
    actionable_rules: list[str] = Field(
        default_factory=list,
        description="Concrete rules injected into future script & topic prompts to fix weaknesses.",
    )
    topics_to_avoid: list[str] = Field(default_factory=list, description="Low-performing angles to avoid.")
    topics_to_double_down: list[str] = Field(default_factory=list, description="High-performing angles to repeat.")


class CommentDecision(BaseModel):
    """AI decision for a single viewer comment or inbox message."""

    item_id: str
    reply_text: str = Field(..., description="Friendly, natural reply in the viewer's language (Bangla/English).")
    contains_suggestion: bool = Field(default=False)
    suggestion_type: str = Field(
        default="none",
        description="'topic' (new video idea), 'improvement' (editing/style feedback), or 'none'.",
    )
    suggestion_summary: str = Field(default="", description="Concise summary of the viewer's suggestion.")
    is_acceptable: bool = Field(
        default=False,
        description="True if the suggestion is constructive, feasible, and valuable for channel growth.",
    )
    decision_reason: str = Field(default="", description="Why the suggestion was accepted or rejected.")


class CommentBatchResult(BaseModel):
    """Batch response from Gemini for multiple comments/messages."""

    decisions: list[CommentDecision] = Field(default_factory=list)


class AutopilotStore:
    """JSON-backed persistent memory for learnings, suggestions, reports, and replied IDs."""

    def __init__(self, data_dir: Path | str = "autopilot_data") -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._memory_file = self.data_dir / "memory.json"
        self._suggestions_file = self.data_dir / "suggestions.json"
        self._replied_file = self.data_dir / "replied_ids.json"
        self._reports_file = self.data_dir / "daily_reports.json"

    # --- Learning Memory (fed into Trend Hunter & Script Generator) ---

    def load_memory(self) -> dict[str, Any]:
        default = {
            "niche": "Bangla Tech, AI & Documentary",
            "actionable_rules": [],
            "topics_to_avoid": [],
            "topics_to_double_down": [],
            "viewer_improvements": [],
            "last_audit_at": "",
            "last_audit_summary": "",
        }
        if not self._memory_file.exists():
            return default
        try:
            loaded = json.loads(self._memory_file.read_text(encoding="utf-8"))
            default.update(loaded)
            return default
        except Exception as exc:
            logger.warning("Failed reading autopilot memory: %s", exc)
            return default

    def save_memory(self, memory: dict[str, Any]) -> None:
        self._memory_file.write_text(json.dumps(memory, indent=2, ensure_ascii=False), encoding="utf-8")

    def update_from_audit(self, audit: PerformanceAudit) -> dict[str, Any]:
        mem = self.load_memory()
        mem["actionable_rules"] = audit.actionable_rules[:10]
        mem["topics_to_avoid"] = audit.topics_to_avoid[:8]
        mem["topics_to_double_down"] = audit.topics_to_double_down[:8]
        mem["last_audit_at"] = datetime.now().isoformat(timespec="seconds")
        mem["last_audit_summary"] = audit.summary
        self.save_memory(mem)
        return mem

    def build_prompt_context(self) -> str:
        """Render saved performance learnings & viewer improvements as prompt instructions."""
        mem = self.load_memory()
        lines: list[str] = []
        if mem.get("actionable_rules"):
            lines.append("Learned Channel Optimization Rules (from past video analytics):")
            for rule in mem["actionable_rules"][:6]:
                lines.append(f"- {rule}")
        if mem.get("viewer_improvements"):
            lines.append("Accepted Viewer Feedback to Apply:")
            for imp in mem["viewer_improvements"][-5:]:
                lines.append(f"- {imp}")
        if mem.get("topics_to_avoid"):
            lines.append("Avoid these low-performing angles: " + ", ".join(mem["topics_to_avoid"][:5]))
        return "\n".join(lines)

    # --- Viewer Suggestions Queue ---

    def load_suggestions(self) -> list[dict[str, Any]]:
        if not self._suggestions_file.exists():
            return []
        try:
            return json.loads(self._suggestions_file.read_text(encoding="utf-8"))
        except Exception:
            return []

    def add_suggestion(self, record: dict[str, Any]) -> None:
        items = self.load_suggestions()
        record.setdefault("captured_at", datetime.now().isoformat(timespec="seconds"))
        record.setdefault("used", False)
        items.insert(0, record)
        self._suggestions_file.write_text(json.dumps(items[:100], indent=2, ensure_ascii=False), encoding="utf-8")

        # If it's an accepted production/style improvement, inject into channel memory immediately
        if record.get("is_acceptable") and record.get("suggestion_type") == "improvement":
            mem = self.load_memory()
            summary = record.get("suggestion_summary", "").strip()
            if summary and summary not in mem["viewer_improvements"]:
                mem["viewer_improvements"].append(summary)
                mem["viewer_improvements"] = mem["viewer_improvements"][-10:]
                self.save_memory(mem)

    def get_pending_topic_suggestions(self) -> list[dict[str, Any]]:
        return [
            s
            for s in self.load_suggestions()
            if s.get("is_acceptable") and s.get("suggestion_type") == "topic" and not s.get("used")
        ]

    def mark_suggestion_used(self, suggestion_summary: str) -> None:
        items = self.load_suggestions()
        changed = False
        for item in items:
            if item.get("suggestion_summary") == suggestion_summary:
                item["used"] = True
                changed = True
        if changed:
            self._suggestions_file.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")

    # --- Replied Comment / Message IDs ---

    def load_replied_ids(self) -> set[str]:
        if not self._replied_file.exists():
            return set()
        try:
            return set(json.loads(self._replied_file.read_text(encoding="utf-8")))
        except Exception:
            return set()

    def mark_replied(self, item_ids: list[str]) -> None:
        existing = self.load_replied_ids()
        existing.update(item_ids)
        # Keep most recent 5000 IDs
        trimmed = list(existing)[-5000:]
        self._replied_file.write_text(json.dumps(trimmed, indent=2), encoding="utf-8")

    # --- Daily Autopilot Reports ---

    def append_report(self, report: dict[str, Any]) -> None:
        reports = self.load_reports()
        report.setdefault("timestamp", datetime.now().isoformat(timespec="seconds"))
        reports.insert(0, report)
        self._reports_file.write_text(json.dumps(reports[:60], indent=2, ensure_ascii=False), encoding="utf-8")

    def load_reports(self) -> list[dict[str, Any]]:
        if not self._reports_file.exists():
            return []
        try:
            return json.loads(self._reports_file.read_text(encoding="utf-8"))
        except Exception:
            return []
