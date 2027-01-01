"""Community bot: YouTube polling + Facebook webhook replies with anti-spam delays and suggestion mining."""

from __future__ import annotations

import logging
import random
import time
from typing import Any

import requests
from pydantic import BaseModel, Field

from config.settings import Settings
from database.db import VideoBrainDB
from modules.gemini_client import GeminiBrain

logger = logging.getLogger(__name__)


class CommentAnalysis(BaseModel):
    """Gemini reply + suggestion extraction for a single viewer comment or DM."""

    reply_text: str = Field(..., min_length=2, description="Natural, engaging reply in the viewer's language.")
    has_video_suggestion: bool = Field(default=False)
    extracted_topic: str = Field(default="", description="Clean video topic extracted if viewer suggested one.")
    priority_score: int = Field(default=50, ge=0, le=100, description="Viral priority score if suggestion exists.")


class CommunityBot:
    """
    Handles YouTube comment polling and Facebook comment/DM webhook events:
    - Never replies twice to the same external_id (checked via interaction_logs).
    - Enforces 30-60s randomized anti-spam delay before live replies.
    - Respects DRY_RUN=true (does not mark drafts as delivered).
    - Extracts constructive viewer video ideas into viewer_suggestions.
    """

    def __init__(self, settings: Settings, db: VideoBrainDB, brain: GeminiBrain) -> None:
        self._settings = settings
        self._db = db
        self._brain = brain

    def handle_incoming_event(
        self,
        platform: str,
        interaction_type: str,
        external_id: str,
        author: str,
        user_text: str,
        recipient_id: str = "",
        respect_delay: bool = True,
    ) -> dict[str, Any]:
        """Process a single comment or DM event idempotently."""
        if not external_id or not user_text.strip():
            return {"status": "ignored", "reason": "empty_event"}

        if self._db.has_replied(external_id):
            logger.info("Skipping already-replied %s %s (%s).", platform, interaction_type, external_id)
            return {"status": "skipped", "reason": "already_replied"}

        analysis = self._analyze_text(platform, interaction_type, author, user_text)

        # Capture constructive video idea into viewer_suggestions
        suggestion_id: int | None = None
        if analysis.has_video_suggestion and analysis.extracted_topic.strip():
            suggestion_id = self._db.upsert_viewer_suggestion(
                platform=platform,
                source_comment_id=external_id,
                author=author,
                raw_comment=user_text,
                extracted_topic=analysis.extracted_topic.strip(),
                priority_score=analysis.priority_score,
                status="pending",
            )
            logger.info(
                "Captured viewer suggestion (id=%s, score=%d): %s",
                suggestion_id,
                analysis.priority_score,
                analysis.extracted_topic,
            )

        # Anti-spam randomized delay before live external reply
        if not self._settings.dry_run and respect_delay:
            low = max(1, self._settings.reply_delay_min_sec)
            high = max(low, self._settings.reply_delay_max_sec)
            delay = random.uniform(low, high)
            logger.info("Anti-spam delay: waiting %.1fs before replying to %s...", delay, external_id)
            time.sleep(delay)

        posted = False
        if self._settings.dry_run:
            logger.info("[DRY_RUN] Would reply to %s %s (%s): %s", platform, interaction_type, external_id, analysis.reply_text)
        elif platform == "facebook":
            if interaction_type == "comment":
                posted = self._reply_fb_comment(external_id, analysis.reply_text)
            elif interaction_type == "dm" and recipient_id:
                posted = self._reply_fb_dm(recipient_id, analysis.reply_text)
        elif platform == "youtube" and interaction_type == "comment":
            posted = self._reply_youtube_comment(external_id, analysis.reply_text)

        # Record in interaction_logs to guarantee we never double-reply
        if posted:
            self._db.log_interaction(
                platform=platform,
                interaction_type=interaction_type,
                external_id=external_id,
                user_text=user_text,
                bot_reply=analysis.reply_text,
            )

        return {
            "status": "replied" if posted else ("dry_run" if self._settings.dry_run else "failed_post"),
            "external_id": external_id,
            "bot_reply": analysis.reply_text,
            "suggestion_id": suggestion_id,
            "extracted_topic": analysis.extracted_topic if analysis.has_video_suggestion else "",
        }

    def poll_youtube_comments(self, max_results: int = 15) -> list[dict[str, Any]]:
        """Poll recent YouTube channel comments and reply to new ones."""
        if not self._settings.youtube_api_key or not self._settings.youtube_channel_id:
            logger.info("YouTube comment polling skipped: YOUTUBE_API_KEY or YOUTUBE_CHANNEL_ID missing.")
            return []

        results: list[dict[str, Any]] = []
        try:
            resp = requests.get(
                "https://www.googleapis.com/youtube/v3/commentThreads",
                params={
                    "part": "snippet",
                    "allThreadsRelatedToChannelId": self._settings.youtube_channel_id,
                    "maxResults": max_results,
                    "order": "time",
                    "key": self._settings.youtube_api_key,
                },
                timeout=15,
            )
            resp.raise_for_status()
            for item in resp.json().get("items", []):
                top = item.get("snippet", {}).get("topLevelComment", {})
                cid = top.get("id", "")
                snip = top.get("snippet", {})
                author = snip.get("authorDisplayName", "Viewer")
                text = snip.get("textOriginal") or snip.get("textDisplay") or ""
                if cid and text:
                    results.append(
                        self.handle_incoming_event(
                            platform="youtube",
                            interaction_type="comment",
                            external_id=cid,
                            author=author,
                            user_text=text,
                        )
                    )
        except Exception as exc:
            logger.warning("YouTube comment polling failed: %s", exc)
        return results

    def _analyze_text(self, platform: str, kind: str, author: str, text: str) -> CommentAnalysis:
        prompt = (
            f"Channel Niche: {self._settings.channel_niche}\n"
            f"Platform: {platform} ({kind})\n"
            f"Viewer ({author}): {text}\n\n"
            f"Task:\n"
            f"1. Write a warm, authentic, concise reply_text in the SAME language the viewer used.\n"
            f"2. If the viewer asks for a specific video topic or gives a constructive content idea, "
            f"set has_video_suggestion=true, extract a crisp extracted_topic, and assign a viral priority_score (0-100).\n"
            f"3. Otherwise set has_video_suggestion=false.\n"
        )
        return self._brain.generate_structured(
            prompt=prompt,
            schema=CommentAnalysis,
            system_instruction="You are a friendly, smart community manager for a growing video creator.",
            temperature=0.6,
        )

    def _reply_fb_comment(self, comment_id: str, reply_text: str) -> bool:
        if not self._settings.fb_page_access_token:
            return False
        try:
            resp = requests.post(
                f"https://graph.facebook.com/v21.0/{comment_id}/comments",
                data={"message": reply_text, "access_token": self._settings.fb_page_access_token},
                timeout=15,
            )
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.warning("FB comment reply failed (%s): %s", comment_id, exc)
            return False

    def _reply_fb_dm(self, recipient_psid: str, reply_text: str) -> bool:
        if not self._settings.fb_page_id or not self._settings.fb_page_access_token:
            return False
        try:
            resp = requests.post(
                f"https://graph.facebook.com/v21.0/{self._settings.fb_page_id}/messages",
                params={"access_token": self._settings.fb_page_access_token},
                json={"recipient": {"id": recipient_psid}, "message": {"text": reply_text}},
                timeout=15,
            )
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.warning("FB DM reply failed (%s): %s", recipient_psid, exc)
            return False

    def _reply_youtube_comment(self, parent_comment_id: str, reply_text: str) -> bool:
        if not self._settings.youtube_token_file.exists():
            logger.info("YouTube reply skipped: OAuth token missing at %s.", self._settings.youtube_token_file)
            return False
        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build

            creds = Credentials.from_authorized_user_file(
                str(self._settings.youtube_token_file),
                scopes=["https://www.googleapis.com/auth/youtube.force-ssl"],
            )
            youtube = build("youtube", "v3", credentials=creds)
            youtube.comments().insert(
                part="snippet",
                body={"snippet": {"parentId": parent_comment_id, "textOriginal": reply_text}},
            ).execute()
            return True
        except Exception as exc:
            logger.warning("YouTube comment reply failed (%s): %s", parent_comment_id, exc)
            return False
