"""FastAPI Meta Webhook server for real-time Facebook Page comments and Messenger DMs."""

from __future__ import annotations

import hashlib
import hmac
import logging
import random
import time
from typing import Any

import requests
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from config.settings import Settings, setup_logging, live_settings
from database.community_db import CommunityDB
from modules.ai_responder import AIResponder, AIResponseResult
from modules.tolet24_assistant import ToLet24FacebookAssistant

settings = Settings()
setup_logging(settings)
logger = logging.getLogger("api.fb_webhook")

app = FastAPI(title="Facebook Community & Suggestion Miner Webhook", version="1.0.0")


def _verify_meta_signature(raw_body: bytes, sig_header: str | None, cfg: Settings = settings) -> None:
    """Validate X-Hub-Signature-256 when META_APP_SECRET is configured."""
    if not cfg.meta_app_secret:
        raise HTTPException(status_code=503, detail="Configure META_APP_SECRET before receiving webhooks.")
    if not sig_header or not sig_header.startswith("sha256="):
        raise HTTPException(status_code=403, detail="Missing X-Hub-Signature-256 header.")
    expected = hmac.new(cfg.meta_app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = sig_header.split("=", 1)[1]
    if not hmac.compare_digest(expected, provided):
        raise HTTPException(status_code=403, detail="Invalid Meta webhook signature.")


def _post_fb_comment_reply(comment_id: str, reply_text: str, token: str) -> bool | None:
    try:
        resp = requests.post(
            f"https://graph.facebook.com/v21.0/{comment_id}/comments",
            data={"message": reply_text, "access_token": token},
            timeout=15, allow_redirects=False,
        )
        if 400 <= resp.status_code < 500 and resp.status_code != 408:
            return False
        if 200 <= resp.status_code < 300 and resp.json().get("id"):
            return True
    except Exception as exc:
        logger.warning("Facebook delivery unconfirmed (%s)", type(exc).__name__)
    return None


def _post_fb_dm_reply(page_id: str, recipient_psid: str, reply_text: str, token: str) -> bool | None:
    try:
        resp = requests.post(
            f"https://graph.facebook.com/v21.0/{page_id}/messages",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "messaging_type": "RESPONSE",
                "recipient": {"id": recipient_psid},
                "message": {"text": reply_text},
            },
            timeout=15, allow_redirects=False,
        )
        if 400 <= resp.status_code < 500 and resp.status_code != 408:
            return False
        if 200 <= resp.status_code < 300 and resp.json().get("message_id"):
            return True
    except Exception as exc:
        logger.warning("Facebook delivery unconfirmed (%s)", type(exc).__name__)
    return None


def process_facebook_event(
    interaction_type: str,
    external_id: str,
    author: str,
    user_text: str,
    recipient_psid: str = "",
    cfg: Settings | None = None,
    db: CommunityDB | None = None,
    responder: AIResponder | None = None,
    respect_delay: bool = True,
) -> dict[str, Any]:
    """
    Core background processor for a single Facebook comment or Messenger DM:
    1. Reserve the event across webhook and poller processes.
    2. Analyze with AIResponder (spam filter + reply + Bengali suggestion extraction).
    3. Save suggestions with priority_score >= 6.
    4. Apply a short delay for live webhook replies.
    5. Post reply via Meta Graph API v21.0 (skipped when DRY_RUN=true) and log interaction.
    """
    active_cfg = cfg or settings
    active_db = db or CommunityDB(active_cfg.db_path)

    if not external_id or not user_text.strip():
        return {"status": "ignored", "reason": "empty"}

    owner = active_db.claim_fb_reply(external_id)
    if not owner:
        return {"status": "skipped", "reason": "already_replied_or_pending"}
    rejected = False
    try:
        result = _handle_claimed_event(active_cfg, active_db, owner, interaction_type, external_id,
                                       author, user_text, recipient_psid, responder, respect_delay)
        rejected = result["status"] == "failed_post"
        return result
    finally:
        active_db.finish_fb_reply(external_id, owner, rejected)


def _handle_claimed_event(active_cfg, active_db, owner, interaction_type, external_id,
                          author, user_text, recipient_psid, responder, respect_delay):
    if responder is None and active_cfg.tolet24_fb_assistant:
        t24 = ToLet24FacebookAssistant(
            api_key=active_cfg.gemini_api_key,
            model=active_cfg.gemini_model,
            base_url=active_cfg.tolet24_api_base,
            search_url=active_cfg.tolet24_search_url,
            knowledge_url=active_cfg.tolet24_knowledge_url,
            tolet24_api_key=active_cfg.tolet24_api_key,
            tolet24_env=active_cfg.tolet24_env,
            settings=active_cfg,
        )
        t24_res = t24.reply(
            user_text=user_text,
            interaction_type=interaction_type,
            author="User",
        )
        analysis = AIResponseResult(
            should_reply=bool(t24_res.get("should_reply")),
            reply_text=str(t24_res.get("reply_text") or ""),
            is_good_suggestion=False,
            extracted_topic="",
            priority_score=1,
        )
    else:
        active_responder = responder or AIResponder(
            api_key=active_cfg.gemini_api_key,
            model=active_cfg.gemini_model,
            niche=active_cfg.channel_niche,
        )
        analysis = active_responder.analyze(
            user_text=user_text,
            platform="facebook",
            interaction_type=interaction_type,
            author="User",
        )

    suggestion_id: int | None = None
    if analysis.is_good_suggestion and analysis.priority_score >= 6 and analysis.extracted_topic.strip():
        suggestion_id = active_db.save_suggestion(
            platform="facebook",
            source_comment_id=external_id,
            raw_comment=user_text,
            extracted_topic=analysis.extracted_topic,
            priority_score=analysis.priority_score,
        )
        logger.info(
            "Saved FB viewer suggestion (id=%s, score=%d): %s",
            suggestion_id,
            analysis.priority_score,
            analysis.extracted_topic,
        )

    if not analysis.should_reply or not analysis.reply_text.strip():
        logger.info("Filtered spam/abusive FB %s (%s); no reply sent.", interaction_type, external_id)
        active_db.log_interaction(
            platform="facebook",
            interaction_type=interaction_type,
            external_id=external_id,
            user_text=user_text,
            bot_reply="[SKIPPED: SPAM/ABUSIVE]",
        )
        return {"status": "filtered_spam", "external_id": external_id, "suggestion_id": suggestion_id}

    # Instant-feel micro-jitter (1-3s for DMs, 2-5s for comments; bypassed in DRY_RUN)
    if not active_cfg.dry_run and respect_delay:
        delay = random.uniform(1.0, 3.0) if interaction_type == "dm" else random.uniform(2.0, 5.0)
        logger.info("Short natural delay %.1fs before replying to FB %s (%s)...", delay, interaction_type, external_id)
        time.sleep(delay)

    posted = False
    if active_cfg.dry_run:
        logger.info("[DRY_RUN] FB %s reply suppressed", interaction_type)
    elif not active_db.begin_fb_dispatch(external_id, owner):
        return {"status": "skipped", "reason": "claim_lost"}
    elif interaction_type == "comment":
        posted = _post_fb_comment_reply(external_id, analysis.reply_text, active_cfg.fb_page_access_token)
    elif interaction_type == "dm" and recipient_psid:
        posted = _post_fb_dm_reply(
            active_cfg.fb_page_id, recipient_psid, analysis.reply_text, active_cfg.fb_page_access_token
        )

    if posted is None:
        return {"status":"review", "external_id":external_id}
    if posted:
        active_db.log_interaction(
            platform="facebook",
            interaction_type=interaction_type,
            external_id=external_id,
            user_text=user_text,
            bot_reply=analysis.reply_text,
        )

    return {
        "status": "replied" if posted else ("dry_run" if active_cfg.dry_run else "failed_post"),
        "external_id": external_id,
        "reply_text": analysis.reply_text,
        "suggestion_id": suggestion_id,
        "extracted_topic": analysis.extracted_topic,
        "priority_score": analysis.priority_score,
    }


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "dry_run": settings.dry_run}


@app.get("/webhook", response_class=PlainTextResponse)
def verify_webhook(
    hub_mode: str = Query(..., alias="hub.mode"),
    hub_verify_token: str = Query(..., alias="hub.verify_token"),
    hub_challenge: str = Query(..., alias="hub.challenge"),
) -> str:
    """Meta Graph API webhook verification endpoint."""
    settings = live_settings()
    if hub_mode == "subscribe" and hub_verify_token not in ("", "change_me_verify_token") and hub_verify_token == settings.meta_webhook_verify_token:
        logger.info("Meta webhook verification succeeded.")
        return hub_challenge
    logger.warning("Meta webhook verification failed (invalid token).")
    raise HTTPException(status_code=403, detail="Invalid verification token.")


def _events(value: Any) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise HTTPException(status_code=400, detail="Expected a list of webhook events.")
    return value


def _event_object(value: Any) -> dict:
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Expected a webhook object.")
    return value


@app.post("/webhook")
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
) -> dict[str, Any]:
    """Immediately return 200 OK to Meta and delegate comment/DM handling to BackgroundTasks."""
    raw_body = await request.body()
    settings = live_settings()
    _verify_meta_signature(raw_body, x_hub_signature_256, settings)
    try:
        payload = _event_object(await request.json())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook JSON.") from exc

    queued = 0
    for entry in _events(payload.get("entry", [])):
        if settings.fb_page_id and entry.get("id") and str(entry["id"]) != settings.fb_page_id:
            continue
        # 1. Page feed comments (verb == "add")
        for change in _events(entry.get("changes", [])):
            if change.get("field") != "feed":
                continue
            val = _event_object(change.get("value") or {})
            if val.get("item") != "comment" or val.get("verb") != "add":
                continue

            sender = _event_object(val.get("from") or {})
            sender_id = str(sender.get("id") or "")
            if settings.fb_page_id and sender_id == settings.fb_page_id:
                continue  # Ignore self-comments from our own Page

            comment_id = str(val.get("comment_id") or "")
            message = str(val.get("message") or "").strip()
            if comment_id and message:
                background_tasks.add_task(
                    process_facebook_event,
                    cfg=settings,
                    interaction_type="comment",
                    external_id=comment_id,
                    author=str(sender.get("name") or "Viewer"),
                    user_text=message,
                )
                queued += 1

        # 2. Messenger DMs
        for msg_event in _events(entry.get("messaging", [])):
            sender_id = str((_event_object(msg_event.get("sender") or {})).get("id") or "")
            msg = _event_object(msg_event.get("message") or {})
            if msg.get("is_echo") or not sender_id or (settings.fb_page_id and sender_id == settings.fb_page_id):
                continue  # Ignore echoes and self-messages

            mid = str(msg.get("mid") or "")
            text = str(msg.get("text") or "").strip()
            if mid and text:
                background_tasks.add_task(
                    process_facebook_event,
                    cfg=settings,
                    interaction_type="dm",
                    external_id=mid,
                    author=f"PSID:{sender_id}",
                    user_text=text,
                    recipient_psid=sender_id,
                )
                queued += 1

    return {"status": "ok", "queued": queued}
