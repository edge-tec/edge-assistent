"""Real-time Comment & Viewer Suggestion Analyzer -> Automatic Script Hook & Topic Optimizer."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import requests

from config.settings import Settings
from database.community_db import CommunityDB
from database.db import VideoBrainDB
from modules.ai_failover import MultiProviderFailoverEngine

logger = logging.getLogger("modules.audience_hook_optimizer")

META_GRAPH = "https://graph.facebook.com/v21.0"
_QUESTION_RE = re.compile(
    r"[?？]|\b(?:how|why|what|when|price|rent|flat|room|part 2|next|please|tutorial|video|link)\b|"
    r"কিভাবে|কীভাবে|কত|কোথায়|কোথায়|চাই|দেখান|বলুন|কেন|করুন|বানান|নিয়ে|নিয়ে|ভাড়া|ভাড়া|দাম",
    re.I,
)


class AudienceHookOptimizer:
    """
    Reads live Facebook/YouTube/WhatsApp viewer comments & suggestions and automatically
    rewrites or upgrades video script hooks, topic angles, CTAs, and active ai_learnings rules.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.db = VideoBrainDB(self.settings.db_path)
        self.comm_db = CommunityDB(self.settings.db_path)

    def collect_realtime_comments(
        self,
        limit: int = 30,
        custom_comments: list[str] | None = None,
    ) -> list[dict[str, str]]:
        """Aggregate live Facebook comments, Community DB interactions, and pending viewer suggestions."""
        items: list[dict[str, str]] = []
        seen: set[str] = set()

        def _add(source: str, text: str) -> None:
            clean = " ".join((text or "").split()).strip()
            if len(clean) < 3:
                return
            key = clean.lower()
            if key in seen:
                return
            seen.add(key)
            items.append({"source": source, "text": clean[:260]})

        for c in custom_comments or []:
            _add("viewer_input", c)

        # 1. Pending viewer suggestions from VideoBrainDB
        try:
            for row in self.db.get_pending_suggestions(limit=15):
                _add(f"suggestion:{row.get('platform', 'community')}", str(row.get("suggested_topic") or row.get("comment_text") or ""))
        except Exception as exc:
            logger.debug("Pending suggestions fetch skipped: %s", exc)

        # 2. Recent viewer comments / messages from CommunityDB (YouTube, Facebook, WhatsApp)
        try:
            for row in self.comm_db.get_recent_logs(limit=25):
                _add(f"{row.get('platform', 'social')}:{row.get('interaction_type', 'comment')}", str(row.get("user_text") or ""))
        except Exception as exc:
            logger.debug("Community logs fetch skipped: %s", exc)

        # 3. Live Facebook Page post comments (real-time Graph API)
        if self.settings.fb_page_id and self.settings.fb_page_access_token:
            try:
                posts_resp = requests.get(
                    f"{META_GRAPH}/{self.settings.fb_page_id}/posts",
                    params={
                        "fields": "id,message,comments.limit(8){message,from}",
                        "limit": 4,
                        "access_token": self.settings.fb_page_access_token,
                    },
                    timeout=10,
                )
                if posts_resp.ok:
                    for post in (posts_resp.json() or {}).get("data", []):
                        for cm in ((post.get("comments") or {}).get("data") or []):
                            _add("facebook_live_comment", str(cm.get("message") or ""))
            except Exception as exc:
                logger.debug("Live Facebook comments fetch skipped: %s", exc)

        return items[:limit]

    def _extract_json_block(self, raw: str) -> dict[str, Any] | None:
        text = (raw or "").strip()
        if not text:
            return None
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _offline_fallback(
        self,
        topic: str,
        current_hook: str,
        comments: list[dict[str, str]],
    ) -> dict[str, Any]:
        questions = [c["text"] for c in comments if _QUESTION_RE.search(c["text"])][:5]
        insights = questions or [c["text"] for c in comments[:4]] or [f"{topic} নিয়ে দর্শকের সরাসরি প্রশ্ন ও বাস্তব সমাধানের চাহিদা"]
        lead_q = insights[0][:80]
        base_topic = (topic or "ভাইরাল শর্ট ভিডিও").strip()
        hooks = [
            f"অনেকেই কমেন্টে জিজ্ঞেস করছেন—'{lead_q}'—আজ মাত্র ৩০ সেকেন্ডে আসল সমাধান দেখুন!",
            f"{base_topic} নিয়ে এই ভুলটা ৯০% মানুষ করছেন, আপনিও কি একই ভুল করছেন?",
            f"কমেন্টের সবচেয়ে বেশি আসা প্রশ্নের উত্তর—{base_topic}-এর আসল ট্রিক জেনে নিন!",
        ]
        return {
            "viewer_insights": insights,
            "upgraded_topic": f"{base_topic} (দর্শকের সরাসরি প্রশ্নের উত্তর)",
            "recommended_hooks": hooks,
            "rewritten_hook": hooks[0] if not current_hook else f"{hooks[0]} ({current_hook[:60]})",
            "cta_line": "আপনার এলাকার নাম বা প্রশ্ন কমেন্টে লিখুন—পরের ভিডিওতেই উত্তর দেব!",
            "actionable_rule": f"ভিডিওর প্রথম ৩ সেকেন্ডে দর্শকের রিয়েল-টাইম প্রশ্ন ('{lead_q[:50]}') দিয়ে হুক শুরু করুন।",
            "provider": "local_heuristic",
        }

    def optimize_script_hook(
        self,
        topic: str,
        current_hook: str = "",
        custom_comments: list[str] | None = None,
        save_learning_rule: bool = True,
    ) -> dict[str, Any]:
        """Analyze live comments & viewer suggestions and automatically upgrade script hook & topic."""
        comments = self.collect_realtime_comments(limit=25, custom_comments=custom_comments)
        comment_block = "\n".join(f"- [{c['source']}] {c['text']}" for c in comments[:18]) or "- (No live comments yet; optimize for high-retention Bangladeshi audience)"

        prompt = (
            f"Topic: {topic}\n"
            f"Current Opening Hook: {current_hook or '(none yet)'}\n"
            f"Channel Niche: {self.settings.channel_niche}\n\n"
            f"Real-Time Viewer Comments & Suggestions:\n{comment_block}\n\n"
            "Return ONLY a valid JSON object (no markdown fences) with these exact keys:\n"
            '{\n'
            '  "viewer_insights": ["short insight 1 in Bangla", "insight 2", "insight 3"],\n'
            '  "upgraded_topic": "sharper viral Bangla topic based on viewer demand",\n'
            '  "recommended_hooks": ["3-second Bangla hook 1", "hook 2", "hook 3"],\n'
            '  "rewritten_hook": "the single strongest upgraded 3-second Bangla opening hook",\n'
            '  "cta_line": "engaging Bangla CTA encouraging comments/shares",\n'
            '  "actionable_rule": "one strict rule in Bangla to apply to future video scripts"\n'
            "}"
        )

        result: dict[str, Any] | None = None
        provider_used = "local_heuristic"

        try:
            engine = MultiProviderFailoverEngine(self.settings)
            preferred = getattr(self.settings, "ai_primary_provider", "gemini") or "gemini"
            ai_res = engine.run_chat_with_tools(
                user_text=prompt,
                system_instruction="You are an elite Bangladeshi viral short-video script & retention optimizer. Always output strict JSON only.",
                tools=[],
                history=[],
                preferred_provider_id=preferred if preferred != "gemini" else "",
                notify_switch=False,
            )
            if ai_res and ai_res[0]:
                parsed = self._extract_json_block(ai_res[0])
                if parsed and parsed.get("rewritten_hook"):
                    result = parsed
                    provider_used = ai_res[1]
        except Exception as exc:
            logger.warning("AudienceHookOptimizer AI call failed, using heuristic fallback: %s", exc)

        if not result:
            result = self._offline_fallback(topic, current_hook, comments)
            provider_used = result.get("provider", "local_heuristic")

        saved_rule_id: int | None = None
        rule_text = str(result.get("actionable_rule") or "").strip()
        if save_learning_rule and len(rule_text) >= 10:
            try:
                saved_rule_id = self.db.insert_learning(
                    video_id=None,
                    performance_tag="WIN",
                    root_cause=f"Real-time viewer comment analysis ({len(comments)} comments) for '{topic}'",
                    actionable_rule=rule_text[:300],
                    is_active=True,
                )
            except Exception as exc:
                logger.warning("Could not persist audience rule to ai_learnings: %s", exc)

        return {
            "ok": True,
            "topic": topic,
            "comments_analyzed": len(comments),
            "provider": provider_used,
            "viewer_insights": result.get("viewer_insights") or [],
            "upgraded_topic": result.get("upgraded_topic") or topic,
            "recommended_hooks": result.get("recommended_hooks") or [],
            "rewritten_hook": result.get("rewritten_hook") or current_hook,
            "cta_line": result.get("cta_line") or "",
            "actionable_rule": rule_text,
            "saved_learning_id": saved_rule_id,
        }
