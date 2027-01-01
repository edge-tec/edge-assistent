"""Dedicated Facebook Page Reels Manager: 3-Step Reels Upload, Reels Analytics, and Comment Auto-Reply."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from config.settings import Settings
from database.community_db import CommunityDB
from database.db import VideoBrainDB
from modules.ai_responder import AIResponder
from modules.gemini_client import GeminiBrain
from modules.media_engine import MediaEngine
from modules.script_generator import GeneratedScript, ScriptGenerator
from modules.video_folder import cleanup_published_video

logger = logging.getLogger("modules.fb_reels")

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"
RUPLOAD_BASE = "https://rupload.facebook.com/video-upload/v21.0"


class FacebookReelsManager:
    """End-to-end Facebook Page Reels creation, official 3-step Reels publishing, analytics, and comment replies."""

    def __init__(
        self,
        settings: Settings,
        db: VideoBrainDB | None = None,
        comm_db: CommunityDB | None = None,
        timeout: int = 30,
    ) -> None:
        self.settings = settings
        self.db = db or VideoBrainDB(settings.db_path)
        self.comm_db = comm_db or CommunityDB(settings.db_path)
        self.timeout = timeout

    def _require_fb_creds(self) -> tuple[str, str]:
        page_id = self.settings.fb_page_id.strip()
        token = self.settings.fb_page_access_token.strip()
        if not page_id or not token:
            raise ValueError(
                "FB_PAGE_ID এবং FB_PAGE_ACCESS_TOKEN সেট করা নেই। আগে ⚙️ Settings & Keys ট্যাবে সেভ করো।"
            )
        return page_id, token

    # ------------------------------------------------------------------
    # 1. Create & Render a 9:16 Facebook Reel
    # ------------------------------------------------------------------
    def create_reel(self, topic: str) -> tuple[GeneratedScript, Path, float]:
        """Generate a scroll-stopping 9:16 Facebook Reel script and render MP4 via MediaEngine."""
        if not self.settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY সেট করা নেই। আগে ⚙️ Settings & Keys ট্যাবে সেভ করো।")

        brain = GeminiBrain(self.settings.gemini_api_key, self.settings.gemini_model, db_path=self.settings.db_path)
        script = ScriptGenerator(self.settings, self.db, brain).generate(
            topic=f"{topic.strip()} (Facebook Reels 9:16 viral scroll-stopper)",
            video_format="short",
        )
        run_dir = self.settings.output_dir / f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_fb_reel"
        rendered = MediaEngine(self.settings).render(script=script, run_dir=run_dir)
        return script, rendered.video_path, rendered.duration_sec

    # ------------------------------------------------------------------
    # 2. Official Meta Graph API v21.0 3-Step Facebook Reels Upload
    # ------------------------------------------------------------------
    def upload_reel(
        self,
        video_path: Path,
        caption: str,
        topic: str = "",
        title: str = "",
        hook_text: str = "",
    ) -> dict[str, Any]:
        """
        Publish a 9:16 MP4 directly as a Facebook Page Reel using Meta's 3-step Reels API:
        Step 1: POST /{page_id}/video_reels (upload_phase=start) -> video_id
        Step 2: POST rupload.facebook.com/video-upload/v21.0/{video_id} -> upload binary
        Step 3: POST /{page_id}/video_reels (upload_phase=finish, video_state=PUBLISHED)
        """
        if self.settings.dry_run:
            raise RuntimeError("DRY_RUN is enabled. Facebook posting is disabled.")
        page_id, token = self._require_fb_creds()
        if not video_path.exists():
            raise FileNotFoundError(f"Reel MP4 not found: {video_path}")

        file_size = video_path.stat().st_size

        # Step 1: Initialize upload session
        start_resp = requests.post(
            f"{GRAPH_API_BASE}/{page_id}/video_reels",
            data={"upload_phase": "start", "access_token": token},
            timeout=self.timeout,
        )
        start_resp.raise_for_status()
        start_data = start_resp.json()
        video_id = str(start_data.get("video_id") or "")
        upload_url = str(start_data.get("upload_url") or f"{RUPLOAD_BASE}/{video_id}")
        if not video_id:
            raise RuntimeError(f"Facebook Reels start failed: {start_data}")

        # Step 2: Upload raw MP4 binary
        with video_path.open("rb") as fh:
            up_resp = requests.post(
                upload_url,
                headers={
                    "Authorization": f"OAuth {token}",
                    "offset": "0",
                    "file_size": str(file_size),
                },
                data=fh.read(),
                timeout=180,
            )
        up_resp.raise_for_status()

        # Step 3: Publish the Reel
        finish_resp = requests.post(
            f"{GRAPH_API_BASE}/{page_id}/video_reels",
            data={
                "upload_phase": "finish",
                "video_id": video_id,
                "video_state": "PUBLISHED",
                "description": caption[:2200],
                "access_token": token,
            },
            timeout=self.timeout,
        )
        finish_resp.raise_for_status()
        finish_data = finish_resp.json()

        db_id = self.db.insert_video(
            platform="facebook",
            platform_video_id=video_id,
            video_format="short",
            topic=topic or title or video_path.stem,
            title=title or caption[:90] or video_path.stem,
            hook_text=hook_text,
            file_path=str(video_path),
        )
        logger.info("Published Facebook Reel video_id=%s (db_id=%d).", video_id, db_id)
        cleanup_published_video(video_path, db=self.db)
        return {
            "db_id": db_id,
            "video_id": video_id,
            "success": bool(finish_data.get("success", True)),
            "deleted_local": True,
            "response": finish_data,
        }

    # ------------------------------------------------------------------
    # 3. Facebook Reels Analytics & Insights
    # ------------------------------------------------------------------
    def fetch_reels_analytics(self, limit: int = 12) -> list[dict[str, Any]]:
        """List recent Facebook Page Reels with plays/views, impressions, CTR, watch time, retention & engagement."""
        page_id, token = self._require_fb_creds()

        resp = requests.get(
            f"{GRAPH_API_BASE}/{page_id}/video_reels",
            params={
                "fields": "id,description,created_time,length,permalink_url,views,likes.summary(true),comments.summary(true)",
                "limit": limit,
                "access_token": token,
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        reels = resp.json().get("data", [])

        rows: list[dict[str, Any]] = []
        for r in reels:
            rid = str(r.get("id") or "")
            if not rid:
                continue

            views = int(r.get("views") or 0)
            length_sec = float(r.get("length") or 0.0)
            likes = int((r.get("likes") or {}).get("summary", {}).get("total_count") or 0)
            comments = int((r.get("comments") or {}).get("summary", {}).get("total_count") or 0)
            impressions = views
            avg_watch_sec = 0.0
            shares = 0

            # Pull detailed video_insights when available
            try:
                ins = requests.get(
                    f"{GRAPH_API_BASE}/{rid}/video_insights",
                    params={
                        "metric": "total_video_impressions,total_video_views,total_video_avg_time_watched,blue_reels_play_count",
                        "access_token": token,
                    },
                    timeout=15,
                )
                if ins.status_code == 200:
                    for item in ins.json().get("data", []):
                        name = item.get("name")
                        vals = item.get("values") or []
                        val = vals[0].get("value") if vals else 0
                        if isinstance(val, (int, float)):
                            if name == "total_video_impressions" and val > 0:
                                impressions = int(val)
                            elif name in ("total_video_views", "blue_reels_play_count") and val > views:
                                views = int(val)
                            elif name == "total_video_avg_time_watched":
                                avg_watch_sec = float(val) / 1000.0
            except Exception as exc:
                logger.warning("Reels insight lookup skipped for %s: %s", rid, exc)

            ctr = round((views / impressions * 100.0), 2) if impressions > 0 else 0.0
            retention = round(min(100.0, (avg_watch_sec / length_sec * 100.0)), 2) if length_sec > 0 else 0.0
            eng_rate = round(((likes + comments + shares) / max(1, views) * 100.0), 2)

            rows.append(
                {
                    "reel_id": rid,
                    "caption": (r.get("description") or f"Reel {rid}")[:90],
                    "created_time": r.get("created_time", ""),
                    "permalink": r.get("permalink_url", ""),
                    "impressions": impressions,
                    "views": views,
                    "ctr_percent": ctr,
                    "avg_watch_sec": round(avg_watch_sec, 1),
                    "retention_percent": retention,
                    "likes": likes,
                    "comments": comments,
                    "engagement_percent": eng_rate,
                }
            )
        return rows

    # ------------------------------------------------------------------
    # 4. Read Reels Comments & AI / Manual Auto-Reply
    # ------------------------------------------------------------------
    def fetch_reel_comments(self, reel_id: str, limit: int = 25) -> list[dict[str, Any]]:
        """Read live comments on a specific Facebook Reel."""
        page_id, token = self._require_fb_creds()
        resp = requests.get(
            f"{GRAPH_API_BASE}/{reel_id}/comments",
            params={
                "fields": "id,message,from,created_time,comment_count",
                "limit": limit,
                "order": "reverse_chronological",
                "access_token": token,
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        comments: list[dict[str, Any]] = []
        for c in resp.json().get("data", []):
            cid = str(c.get("id") or "")
            sender = c.get("from") or {}
            sender_id = str(sender.get("id") or "")
            if not cid or sender_id == page_id:
                continue
            comments.append(
                {
                    "comment_id": cid,
                    "reel_id": reel_id,
                    "author": str(sender.get("name") or "Viewer"),
                    "message": str(c.get("message") or "").strip(),
                    "created_time": c.get("created_time", ""),
                    "already_replied": self.comm_db.is_already_replied(cid),
                }
            )
        return comments

    def post_comment_reply(self, comment_id: str, reply_text: str, user_text: str = "") -> bool:
        """Post a direct reply to a Facebook Reel comment and log it in interaction_logs."""
        if self.settings.dry_run:
            raise RuntimeError("DRY_RUN is enabled. Facebook posting is disabled.")
        _, token = self._require_fb_creds()
        resp = requests.post(
            f"{GRAPH_API_BASE}/{comment_id}/comments",
            data={"message": reply_text.strip(), "access_token": token},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        self.comm_db.log_interaction(
            platform="facebook",
            interaction_type="comment",
            external_id=comment_id,
            user_text=user_text or "(manual reply)",
            bot_reply=reply_text.strip(),
        )
        return True

    def auto_reply_reel_comments(self, reel_id: str, limit: int = 20) -> list[dict[str, Any]]:
        """Read unreplied comments on a Reel, reply in Bengali/Banglish/English via AIResponder, and mine suggestions."""
        if not self.settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY সেট করা নেই। আগে ⚙️ Settings & Keys ট্যাবে সেভ করো।")

        responder = AIResponder(
            api_key=self.settings.gemini_api_key,
            model=self.settings.gemini_model,
            niche=self.settings.channel_niche,
        )
        comments = self.fetch_reel_comments(reel_id, limit=limit)
        outcomes: list[dict[str, Any]] = []

        for c in comments:
            if c["already_replied"] or not c["message"]:
                continue

            analysis = responder.analyze(
                user_text=c["message"],
                platform="facebook",
                interaction_type="comment",
                author=c["author"],
            )

            suggestion_saved = ""
            if analysis.is_good_suggestion and analysis.priority_score >= 6 and analysis.extracted_topic.strip():
                self.comm_db.save_suggestion(
                    platform="facebook",
                    source_comment_id=c["comment_id"],
                    raw_comment=c["message"],
                    extracted_topic=analysis.extracted_topic,
                    priority_score=analysis.priority_score,
                )
                suggestion_saved = f"{analysis.extracted_topic} (Score {analysis.priority_score})"

            if not analysis.should_reply or not analysis.reply_text.strip():
                self.comm_db.log_interaction("facebook", "comment", c["comment_id"], c["message"], "[SKIPPED: SPAM]")
                outcomes.append({"author": c["author"], "comment": c["message"], "status": "Filtered Spam", "reply": ""})
                continue

            posted = False
            try:
                posted = self.post_comment_reply(c["comment_id"], analysis.reply_text, user_text=c["message"])
            except Exception as exc:
                logger.warning("Failed replying to Reel comment %s: %s", c["comment_id"], exc)

            outcomes.append(
                {
                    "author": c["author"],
                    "comment": c["message"],
                    "status": "Replied" if posted else "Failed",
                    "reply": analysis.reply_text,
                    "suggestion": suggestion_saved,
                }
            )
        return outcomes
