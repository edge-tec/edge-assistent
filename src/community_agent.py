"""Real-time YouTube & Facebook Comment/Message Auto-Responder + Viewer Suggestion Miner."""

from __future__ import annotations

import logging
from typing import Any

import requests
from google import genai
from modules.meter import measured
from google.genai import types

from src.autopilot_store import AutopilotStore, CommentBatchResult

logger = logging.getLogger(__name__)


class CommunityAgent:
    """
    Monitors YouTube comments, Facebook Page comments, and Facebook Messenger inbox:
    1. Generates natural human-like Bangla/English replies and posts them (when live_reply=True).
    2. Captures viewer suggestions (new topic requests or editing/style feedback).
    3. Evaluates feasibility & viral value, queuing accepted suggestions for future videos.
    """

    FALLBACK_MODELS: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash")

    def __init__(
        self,
        gemini_api_key: str,
        store: AutopilotStore,
        model: str = "gemini-3.5-flash-lite",
        youtube_api_key: str = "",
        youtube_channel_id: str = "",
        fb_page_id: str = "",
        fb_access_token: str = "",
    ) -> None:
        self._quota_key = gemini_api_key
        self._client = genai.Client(api_key=gemini_api_key, http_options={"retry_options": {"attempts": 1}, "timeout": 30_000})
        self._store = store
        self._model = model
        self._yt_key = youtube_api_key.strip()
        self._yt_channel = youtube_channel_id.strip()
        self._fb_page = fb_page_id.strip()
        self._fb_token = fb_access_token.strip()

    def sync_and_respond(
        self,
        niche: str,
        live_reply: bool = False,
        manual_comments: list[str] | None = None,
    ) -> dict[str, Any]:
        """
        Fetch unreplied comments/messages (or process manual test comments),
        generate AI replies + evaluate suggestions, and optionally post live replies.
        """
        from config.settings import live_settings
        live_reply = live_reply and not live_settings().dry_run
        replied_ids = self._store.load_replied_ids()
        inbox_items: list[dict[str, str]] = []

        if manual_comments:
            for idx, txt in enumerate(manual_comments, start=1):
                if txt.strip():
                    inbox_items.append(
                        {
                            "item_id": f"manual_{idx}",
                            "platform": "manual",
                            "kind": "comment",
                            "author": "Viewer",
                            "text": txt.strip(),
                            "target_id": "",
                        }
                    )
        else:
            if self._yt_key and self._yt_channel:
                inbox_items.extend(self._fetch_youtube_comments(replied_ids))
            if self._fb_page and self._fb_token:
                inbox_items.extend(self._fetch_facebook_comments(replied_ids))
                inbox_items.extend(self._fetch_facebook_messages(replied_ids))

        if not inbox_items:
            return {
                "processed": 0,
                "replied_live": 0,
                "suggestions_captured": 0,
                "suggestions_accepted": 0,
                "items": [],
            }

        decisions = self._analyze_batch(inbox_items[:20], niche=niche)
        by_id = {d.item_id: d for d in decisions}

        replied_live = 0
        suggestions_captured = 0
        suggestions_accepted = 0
        newly_replied_ids: list[str] = []
        summary_rows: list[dict[str, Any]] = []

        for item in inbox_items[:20]:
            dec = by_id.get(item["item_id"])
            if not dec:
                continue

            posted = False
            post_note = "Dry run (not posted)"
            if live_reply and item["platform"] == "facebook":
                if item["kind"] == "comment":
                    posted, post_note = self._post_fb_comment_reply(item["item_id"], dec.reply_text)
                elif item["kind"] == "message":
                    posted, post_note = self._post_fb_message_reply(item["target_id"], dec.reply_text)
                if posted:
                    replied_live += 1
                    newly_replied_ids.append(item["item_id"])
            elif live_reply and item["platform"] == "youtube":
                post_note = "YouTube reply requires OAuth2 write token (draft saved)."

            if dec.contains_suggestion and dec.suggestion_summary.strip():
                suggestions_captured += 1
                if dec.is_acceptable:
                    suggestions_accepted += 1
                self._store.add_suggestion(
                    {
                        "platform": item["platform"],
                        "author": item["author"],
                        "original_text": item["text"],
                        "suggestion_type": dec.suggestion_type,
                        "suggestion_summary": dec.suggestion_summary,
                        "is_acceptable": dec.is_acceptable,
                        "decision_reason": dec.decision_reason,
                    }
                )

            summary_rows.append(
                {
                    "platform": item["platform"],
                    "kind": item["kind"],
                    "author": item["author"],
                    "viewer_text": item["text"],
                    "ai_reply": dec.reply_text,
                    "posted": posted,
                    "status": post_note,
                    "suggestion": dec.suggestion_summary if dec.contains_suggestion else "",
                    "suggestion_type": dec.suggestion_type,
                    "accepted": dec.is_acceptable,
                    "reason": dec.decision_reason,
                }
            )

        if newly_replied_ids:
            self._store.mark_replied(newly_replied_ids)

        return {
            "processed": len(summary_rows),
            "replied_live": replied_live,
            "suggestions_captured": suggestions_captured,
            "suggestions_accepted": suggestions_accepted,
            "items": summary_rows,
        }

    def _analyze_batch(self, items: list[dict[str, str]], niche: str) -> list[Any]:
        formatted = "\n".join(
            f"- id={it['item_id']} | platform={it['platform']} | kind={it['kind']} | "
            f"author={it['author']} | text={it['text']}"
            for it in items
        )
        prompt = (
            f"You are the Community Manager & Viral Growth Analyst for a creator in the '{niche}' niche.\n"
            f"For each incoming viewer comment or message below:\n"
            f"1. Write a warm, concise, human-sounding reply_text in the SAME language the viewer used "
            f"(Bangla for Bangla/Banglish viewers, English for English viewers). Encourage engagement.\n"
            f"2. Check if the viewer gave a suggestion (either a new video topic request -> suggestion_type='topic', "
            f"or feedback on subtitles/voice/editing/pacing -> suggestion_type='improvement', otherwise 'none').\n"
            f"3. Evaluate is_acceptable=true ONLY if the suggestion is constructive, realistic, safe, and likely to "
            f"boost views/retention/engagement for this '{niche}' channel. Otherwise is_acceptable=false.\n"
            f"4. Return one decision per item_id.\n\n"
            f"Incoming items:\n{formatted}\n"
        )

        models = [self._model] + [m for m in self.FALLBACK_MODELS if m != self._model]
        for model_name in models:
            try:
                resp = measured(self._client.models.generate_content, _key=self._quota_key,
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_json_schema=CommentBatchResult.model_json_schema(),
                        temperature=0.6,
                    ),
                )
                if resp.text:
                    return CommentBatchResult.model_validate_json(resp.text).decisions
            except Exception as exc:
                logger.warning("Community batch analysis failed with %s: %s", model_name, exc)
                if "404" in str(exc) or "NOT_FOUND" in str(exc):
                    continue
                break
        return []

    def _fetch_youtube_comments(self, replied_ids: set[str], max_results: int = 15) -> list[dict[str, str]]:
        """Fetch recent top-level comments across the YouTube channel."""
        try:
            resp = requests.get(
                "https://www.googleapis.com/youtube/v3/commentThreads",
                params={
                    "part": "snippet",
                    "allThreadsRelatedToChannelId": self._yt_channel,
                    "maxResults": max_results,
                    "order": "time",
                    "key": self._yt_key,
                },
                timeout=15,
            )
            resp.raise_for_status()
            items: list[dict[str, str]] = []
            for th in resp.json().get("items", []):
                top = th.get("snippet", {}).get("topLevelComment", {})
                cid = top.get("id", "")
                snip = top.get("snippet", {})
                if not cid or cid in replied_ids:
                    continue
                items.append(
                    {
                        "item_id": cid,
                        "platform": "youtube",
                        "kind": "comment",
                        "author": snip.get("authorDisplayName", "Viewer"),
                        "text": snip.get("textOriginal") or snip.get("textDisplay") or "",
                        "target_id": cid,
                    }
                )
            return items
        except Exception as exc:
            logger.warning("YouTube comments fetch failed: %s", exc)
            return []

    def _fetch_facebook_comments(self, replied_ids: set[str], post_limit: int = 5) -> list[dict[str, str]]:
        """Fetch recent comments on the Facebook Page's latest posts."""
        try:
            resp = requests.get(
                f"https://graph.facebook.com/v21.0/{self._fb_page}/posts",
                params={
                    "fields": "id,comments.limit(10){id,message,from,created_time}",
                    "limit": post_limit,
                    "access_token": self._fb_token,
                },
                timeout=15,
            )
            resp.raise_for_status()
            items: list[dict[str, str]] = []
            for post in resp.json().get("data", []):
                for c in (post.get("comments") or {}).get("data", []):
                    cid = c.get("id", "")
                    sender = c.get("from") or {}
                    if not cid or cid in replied_ids or sender.get("id") == self._fb_page:
                        continue
                    text = (c.get("message") or "").strip()
                    if text:
                        items.append(
                            {
                                "item_id": cid,
                                "platform": "facebook",
                                "kind": "comment",
                                "author": sender.get("name", "Viewer"),
                                "text": text,
                                "target_id": cid,
                            }
                        )
            return items
        except Exception as exc:
            logger.warning("Facebook comments fetch failed: %s", exc)
            return []

    def _fetch_facebook_messages(self, replied_ids: set[str], conv_limit: int = 8) -> list[dict[str, str]]:
        """Fetch recent unreplied incoming Facebook Page Messenger messages."""
        try:
            resp = requests.get(
                f"https://graph.facebook.com/v21.0/{self._fb_page}/conversations",
                params={
                    "fields": "id,messages.limit(2){id,message,from,created_time}",
                    "limit": conv_limit,
                    "access_token": self._fb_token,
                },
                timeout=15,
            )
            resp.raise_for_status()
            items: list[dict[str, str]] = []
            for conv in resp.json().get("data", []):
                msgs = (conv.get("messages") or {}).get("data", [])
                if not msgs:
                    continue
                latest = msgs[0]
                mid = latest.get("id", "")
                sender = latest.get("from") or {}
                sender_id = sender.get("id", "")
                # Only reply if the latest message in the thread is from a viewer, not our own page
                if not mid or mid in replied_ids or not sender_id or sender_id == self._fb_page:
                    continue
                text = (latest.get("message") or "").strip()
                if text:
                    items.append(
                        {
                            "item_id": mid,
                            "platform": "facebook",
                            "kind": "message",
                            "author": sender.get("name", "Follower"),
                            "text": text,
                            "target_id": sender_id,
                        }
                    )
            return items
        except Exception as exc:
            logger.warning("Facebook messages fetch failed: %s", exc)
            return []

    def _post_fb_comment_reply(self, comment_id: str, reply_text: str) -> tuple[bool, str]:
        try:
            resp = requests.post(
                f"https://graph.facebook.com/v21.0/{comment_id}/comments",
                data={"message": reply_text, "access_token": self._fb_token},
                timeout=15,
            )
            resp.raise_for_status()
            return True, "Posted Facebook comment reply."
        except Exception as exc:
            return False, f"FB comment reply failed: {exc}"

    def _post_fb_message_reply(self, recipient_psid: str, reply_text: str) -> tuple[bool, str]:
        try:
            resp = requests.post(
                f"https://graph.facebook.com/v21.0/{self._fb_page}/messages",
                params={"access_token": self._fb_token},
                json={
                    "recipient": {"id": recipient_psid},
                    "message": {"text": reply_text},
                },
                timeout=15,
            )
            resp.raise_for_status()
            return True, "Sent Facebook Messenger reply."
        except Exception as exc:
            return False, f"FB message reply failed: {exc}"
