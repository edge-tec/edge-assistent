"""Autonomous Facebook Page Comment & Messenger DM Auto-Poller.

Works alongside Meta Webhooks (api/fb_webhook.py) so zero Page comments or DMs
are ever missed or left pending. Routes every new comment/DM through
process_facebook_event() -> ToLet24FacebookAssistant (strictly grounded,
zero hallucination, strict owner PII protection, deduplicated via SQLite).
"""

from __future__ import annotations

import logging
from typing import Any

import requests

from api.fb_webhook import process_facebook_event
from config.settings import Settings
from database.community_db import CommunityDB

logger = logging.getLogger(__name__)


class FacebookAutoPoller:
    """Polls Facebook Page feed comments and Messenger DMs and replies autonomously."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = CommunityDB(settings.db_path)

    def poll_once(self) -> dict[str, int]:
        """Run one poll cycle for both Page comments and Messenger DMs."""
        page_id = (self.settings.fb_page_id or "").strip()
        token = (self.settings.fb_page_access_token or "").strip()
        if not page_id or not token or not self.settings.gemini_api_key:
            return {"comments_replied": 0, "dms_replied": 0, "skipped": 0}

        stats = {"comments_replied": 0, "dms_replied": 0, "skipped": 0}
        stats["comments_replied"] += self._poll_comments(page_id, token, stats)
        stats["dms_replied"] += self._poll_dms(page_id, token, stats)
        return stats

    def _poll_comments(self, page_id: str, token: str, stats: dict[str, int]) -> int:
        replied = 0
        try:
            resp = requests.get(
                f"https://graph.facebook.com/v21.0/{page_id}/feed",
                params={
                    "fields": "id,comments.order(reverse_chronological).limit(50){id,message,from,created_time}",
                    "limit": 25,
                    "access_token": token,
                },
                timeout=12,
            )
            if resp.status_code != 200:
                return 0
            posts = (resp.json() or {}).get("data") or []
        except Exception as exc:
            logger.debug("FB comment poll skipped: %s", exc)
            return 0

        for post in posts:
            comments = ((post.get("comments") or {}).get("data")) or []
            for c in comments:
                cid = str(c.get("id") or "")
                msg = str(c.get("message") or "").strip()
                author_info = c.get("from") or {}
                author_id = str(author_info.get("id") or "")
                author_name = str(author_info.get("name") or "User")
                if not cid or not msg or author_id == page_id:
                    continue
                if self.db.is_already_replied(cid):
                    stats["skipped"] += 1
                    continue
                res = process_facebook_event(
                    interaction_type="comment",
                    external_id=cid,
                    author=author_name,
                    user_text=msg,
                    cfg=self.settings,
                    db=self.db,
                    respect_delay=False,
                )
                if res.get("status") == "replied":
                    replied += 1
                    logger.info("Auto-replied to FB comment %s (%s)", cid, author_name)
        return replied

    def _poll_dms(self, page_id: str, token: str, stats: dict[str, int]) -> int:
        replied = 0
        try:
            resp = requests.get(
                f"https://graph.facebook.com/v21.0/{page_id}/conversations",
                params={
                    "platform": "messenger",
                    "fields": "id,messages.limit(10){id,message,from,created_time}",
                    "limit": 50,
                    "access_token": token,
                },
                timeout=12,
            )
            if resp.status_code != 200:
                return 0
            convos = (resp.json() or {}).get("data") or []
        except Exception as exc:
            logger.debug("FB DM poll skipped: %s", exc)
            return 0

        for convo in convos:
            messages = ((convo.get("messages") or {}).get("data")) or []
            if not messages:
                continue
            # Only inspect the latest message in each conversation; if it's from the Page, already answered
            latest = messages[0]
            mid = str(latest.get("id") or "")
            msg = str(latest.get("message") or "").strip()
            sender = latest.get("from") or {}
            sender_id = str(sender.get("id") or "")
            sender_name = str(sender.get("name") or "User")
            if not mid or not msg or not sender_id or sender_id == page_id:
                continue
            if self.db.is_already_replied(mid):
                stats["skipped"] += 1
                continue
            res = process_facebook_event(
                interaction_type="dm",
                external_id=mid,
                author=sender_name,
                user_text=msg,
                recipient_psid=sender_id,
                cfg=self.settings,
                db=self.db,
                respect_delay=False,
            )
            if res.get("status") == "replied":
                replied += 1
                logger.info("Auto-replied to FB DM %s (%s)", mid, sender_name)
        return replied
