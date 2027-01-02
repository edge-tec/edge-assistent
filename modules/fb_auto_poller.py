"""Recover recent unanswered Facebook events alongside the signed webhook."""
from __future__ import annotations

import logging
import time
from datetime import datetime
from urllib.parse import urlsplit, parse_qs

import requests

from api.fb_webhook import process_facebook_event
from config.settings import Settings
from database.community_db import CommunityDB

logger = logging.getLogger(__name__)
GRAPH = "https://graph.facebook.com/v21.0"


class FacebookAutoPoller:
    """Follow Graph pagination, including the nested comments and messages edges."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = CommunityDB(settings.db_path)

    def _pages(self, stats, url, params, initial):
        seen = set()
        page = initial
        while page is not None or url:
            if page is None:
                if url in seen or urlsplit(url).netloc != "graph.facebook.com" or not url.startswith("https://"):
                    stats["errors"] += 1
                    return
                seen.add(url)
                try:
                    response = requests.get(url, params=params, timeout=12, allow_redirects=False,
                        headers={"Authorization": "Bearer " + self.settings.fb_page_access_token.strip()})
                    if response.status_code != 200:
                        stats["errors"] += 1
                        return
                    page = response.json()
                except (requests.RequestException, ValueError):
                    stats["errors"] += 1
                    return
            if not isinstance(page, dict) or not isinstance(page.get("data"), list):
                stats["errors"] += 1
                return
            yield page
            url = (page.get("paging") or {}).get("next")
            page = params = None

    def _items(self, stats, *, url=None, params=None, initial=None):
        """Always check the newest page, rotating through older feed/conversation pages.
        Persist only pagination cursors, never Graph URLs or credentials.
        """
        if initial is not None:
            for page in self._pages(stats, None, None, initial):
                yield from (item for item in page["data"] if isinstance(item, dict))
            return
        if not url:
            return
        key = url.split("/")[-1] + ":" + self.settings.fb_page_id
        with self.db.connect() as db:
            row = db.execute("SELECT cursor FROM fb_poll_progress WHERE edge=?", (key,)).fetchone()
        resume = row[0] if row else ""
        pages = self._pages(stats, url, params, None)
        for index in range(5):
            page = next(pages, None)
            if page is None:
                break
            yield from (item for item in page["data"] if isinstance(item, dict))
            paging = page.get("paging") or {}
            link = paging.get("next")
            if not link:
                break
            if index == 0 and resume:
                pages = self._pages(stats, url, dict(params, after=resume), None)
        else:
            cursor = (paging.get("cursors") or {}).get("after") or parse_qs(urlsplit(link).query).get("after", [""])[0]
            if cursor:
                with self.db.connect() as db:
                    db.execute("INSERT OR REPLACE INTO fb_poll_progress VALUES(?,?)", (key, cursor))
                return
            # Edges without cursors still have a Graph-provided next link.
            for page in pages:
                yield from (item for item in page["data"] if isinstance(item, dict))
        if resume:
            with self.db.connect() as db:
                db.execute("DELETE FROM fb_poll_progress WHERE edge=?", (key,))

    @staticmethod
    def _recent(item, cutoff):
        stamp = item.get("created_time") or item.get("updated_time")
        if not stamp:
            return False
        try:
            return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp() > cutoff
        except (ValueError, OverflowError, OSError):
            return False

    def _handle(self, kind, item, stats):
        sender = item.get("from") or {}
        sender_id = str(sender.get("id") or "")
        event = str(item.get("id") or "")
        text = str(item.get("message") or "").strip()
        if not event or not text or not sender_id or sender_id == self.settings.fb_page_id:
            stats["skipped"] += 1
            return
        try:
            if self.db.is_already_replied(event):
                stats["skipped"] += 1
                return
            result = process_facebook_event(
                interaction_type=kind, external_id=event, author=str(sender.get("name") or "User"),
                user_text=text, recipient_psid=sender_id if kind == "dm" else "",
                cfg=self.settings, db=self.db, respect_delay=False)
        except Exception as exc:
            logger.warning("Facebook %s processing failed (%s)", kind, type(exc).__name__)
            stats["errors"] += 1
            return
        if result["status"] == "replied":
            stats[kind + "s_replied"] += 1
        elif result["status"] in ("review", "failed_post"):
            stats["errors"] += 1
        else:
            stats["skipped"] += 1

    def poll_once(self) -> dict[str, int]:
        page_id = (self.settings.fb_page_id or "").strip()
        stats = {"comments_replied": 0, "dms_replied": 0, "skipped": 0, "errors": 0}
        if self.settings.dry_run or not page_id or not self.settings.fb_page_access_token:
            return stats

        # Never send historical replies when connecting a Page for the first time.
        cutoff = time.time() - 86400
        posts = self._items(stats, url=f"{GRAPH}/{page_id}/feed", params={
            "fields": "id,comments.order(reverse_chronological).limit(50){id,message,from,created_time,comments.limit(20){from}}",
            "limit": 25,
        })
        for post in posts:
            for comment in self._items(stats, initial=post.get("comments")):
                if not comment.get("created_time"):
                    stats["skipped"] += 1
                    continue
                if not self._recent(comment, cutoff):
                    break
                # Strict 1-reply-only guard: if our Page already replied on Facebook, never reply a second time!
                sub_replies = ((comment.get("comments") or {}).get("data")) or []
                already_replied_on_fb = any(
                    str((sr.get("from") or {}).get("id") or "") == page_id
                    for sr in sub_replies
                    if isinstance(sr, dict)
                )
                cid = str(comment.get("id") or "")
                if already_replied_on_fb:
                    if cid and not self.db.is_already_replied(cid):
                        self.db.log_interaction(
                            platform="facebook",
                            interaction_type="comment",
                            external_id=cid,
                            user_text=str(comment.get("message") or "")[:300],
                            bot_reply="(Already replied on Facebook Page)",
                        )
                    stats["skipped"] += 1
                    continue
                self._handle("comment", comment, stats)

        conversations = self._items(stats, url=f"{GRAPH}/{page_id}/conversations", params={
            "platform": "messenger", "fields": "id,updated_time,messages.limit(10){id,message,from,created_time}",
            "limit": 50,
        })
        for conversation in conversations:
            if conversation.get("updated_time") and not self._recent(conversation, cutoff):
                continue
            pending = []
            for message in self._items(stats, initial=conversation.get("messages")):
                if str((message.get("from") or {}).get("id") or "") == page_id:
                    break
                if not self._recent(message, cutoff):
                    break
                mid = str(message.get("id") or "")
                if mid and self.db.is_already_replied(mid):
                    break
                pending.append(message)
            if not pending:
                continue
            for message in reversed(pending):
                self._handle("dm", message, stats)
        if stats["errors"]:
            logger.warning("Facebook polling encountered %d errors", stats["errors"])
        return stats
