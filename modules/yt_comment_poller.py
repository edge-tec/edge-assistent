"""Cron-scheduled YouTube Comment Poller, Auto-Responder, and Viewer Suggestion Miner.

Crontab entry (runs every 10 minutes):
    */10 * * * * cd /opt/ai-growth-engine && /usr/bin/flock -n /tmp/yt_poller.lock /opt/ai-growth-engine/.venv/bin/python /opt/ai-growth-engine/modules/yt_comment_poller.py >> /opt/ai-growth-engine/logs/yt_poller.log 2>&1
"""

from __future__ import annotations

import logging
import random
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings, setup_logging
from database.community_db import CommunityDB
from modules.ai_responder import AIResponder

logger = logging.getLogger("modules.yt_comment_poller")

YT_FORCE_SSL_SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]


class YouTubeCommentPoller:
    """Polls latest 20 YouTube channel comments, filters spam/self/duplicates, replies, and mines suggestions."""

    def __init__(
        self,
        settings: Settings | None = None,
        db: CommunityDB | None = None,
        responder: AIResponder | None = None,
    ) -> None:
        self._settings = settings or Settings()
        self._db = db or CommunityDB(self._settings.db_path)
        self._responder = responder or AIResponder(
            api_key=self._settings.gemini_api_key,
            model=self._settings.gemini_model,
            niche=self._settings.channel_niche,
        )

    def _build_youtube_service(self) -> Any | None:
        token_path = self._settings.youtube_token_file
        if not token_path.exists():
            logger.warning("YouTube OAuth token file not found at %s.", token_path)
            return None

        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        creds = Credentials.from_authorized_user_file(str(token_path), scopes=YT_FORCE_SSL_SCOPES)
        if creds and creds.expired and creds.refresh_token:
            logger.info("Refreshing expired YouTube OAuth2 token (%s)...", token_path)
            creds.refresh(Request())
            token_path.write_text(creds.to_json(), encoding="utf-8")

        return build("youtube", "v3", credentials=creds, cache_discovery=False)

    def poll_and_reply(self, max_results: int = 20, respect_delay: bool = True) -> list[dict[str, Any]]:
        """Fetch latest 20 comments via commentThreads.list, analyze, reply, and save suggestions."""
        channel_id = self._settings.youtube_channel_id
        if not channel_id:
            logger.warning("YOUTUBE_CHANNEL_ID is not configured; skipping poll.")
            return []

        youtube = self._build_youtube_service()
        if youtube is None:
            return []

        resp = (
            youtube.commentThreads()
            .list(
                part="snippet",
                allThreadsRelatedToChannelId=channel_id,
                maxResults=max_results,
                order="time",
            )
            .execute()
        )

        results: list[dict[str, Any]] = []
        for thread in resp.get("items", []):
            top = thread.get("snippet", {}).get("topLevelComment", {})
            comment_id = str(top.get("id") or "")
            snip = top.get("snippet") or {}
            author_channel_id = str((snip.get("authorChannelId") or {}).get("value") or "")
            author_name = str(snip.get("authorDisplayName") or "Viewer")
            user_text = str(snip.get("textOriginal") or snip.get("textDisplay") or "").strip()

            if not comment_id or not user_text:
                continue
            if author_channel_id == channel_id:
                continue  # Skip our own channel's comments

            outcome = self.process_single_comment(
                comment_id=comment_id,
                author_name=author_name,
                user_text=user_text,
                youtube_service=youtube,
                respect_delay=respect_delay,
            )
            results.append(outcome)

        logger.info("YouTubeCommentPoller finished: processed %d comment(s).", len(results))
        return results

    def process_single_comment(
        self,
        comment_id: str,
        author_name: str,
        user_text: str,
        youtube_service: Any | None = None,
        respect_delay: bool = True,
    ) -> dict[str, Any]:
        """Deduplicate, analyze, save high-priority suggestions (>= 6), reply, and log."""
        if self._db.is_already_replied(comment_id):
            logger.info("Skipping already-replied YouTube comment (%s).", comment_id)
            return {"status": "skipped", "reason": "already_replied", "external_id": comment_id}

        analysis = self._responder.analyze(
            user_text=user_text,
            platform="youtube",
            interaction_type="comment",
            author=author_name,
        )

        suggestion_id: int | None = None
        if analysis.is_good_suggestion and analysis.priority_score >= 6 and analysis.extracted_topic.strip():
            suggestion_id = self._db.save_suggestion(
                platform="youtube",
                source_comment_id=comment_id,
                raw_comment=user_text,
                extracted_topic=analysis.extracted_topic,
                priority_score=analysis.priority_score,
            )
            logger.info(
                "Saved YouTube viewer suggestion (id=%s, score=%d): %s",
                suggestion_id,
                analysis.priority_score,
                analysis.extracted_topic,
            )

        if not analysis.should_reply or not analysis.reply_text.strip():
            logger.info("Filtered spam/abusive YouTube comment (%s).", comment_id)
            self._db.log_interaction(
                platform="youtube",
                interaction_type="comment",
                external_id=comment_id,
                user_text=user_text,
                bot_reply="[SKIPPED: SPAM/ABUSIVE]",
            )
            return {"status": "filtered_spam", "external_id": comment_id, "suggestion_id": suggestion_id}

        if not self._settings.dry_run and respect_delay:
            delay = random.uniform(30.0, 60.0)
            logger.info("Anti-spam delay %.1fs before replying to YT comment %s...", delay, comment_id)
            time.sleep(delay)

        posted = False
        if self._settings.dry_run:
            logger.info("[DRY_RUN] YT comment reply (%s): %s", comment_id, analysis.reply_text)
        elif youtube_service is not None:
            try:
                youtube_service.comments().insert(
                    part="snippet",
                    body={"snippet": {"parentId": comment_id, "textOriginal": analysis.reply_text}},
                ).execute()
                posted = True
            except Exception as exc:
                logger.warning("Failed posting YouTube reply (%s): %s", comment_id, exc)

        if posted:
            self._db.log_interaction(
                platform="youtube",
                interaction_type="comment",
                external_id=comment_id,
                user_text=user_text,
                bot_reply=analysis.reply_text,
            )

        return {
            "status": "replied" if posted else ("dry_run" if self._settings.dry_run else "failed_post"),
            "external_id": comment_id,
            "reply_text": analysis.reply_text,
            "suggestion_id": suggestion_id,
            "extracted_topic": analysis.extracted_topic,
            "priority_score": analysis.priority_score,
        }


def main() -> int:
    cfg = Settings()
    setup_logging(cfg)
    try:
        YouTubeCommentPoller(settings=cfg).poll_and_reply(max_results=20)
        return 0
    except Exception as exc:
        logger.exception("YouTubeCommentPoller crashed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
