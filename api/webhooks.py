"""FastAPI server handling Meta (Facebook Page) Webhook verification and real-time comment/DM events."""

from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from config.settings import Settings, setup_logging
from database.db import VideoBrainDB
from modules.community_bot import CommunityBot
from modules.gemini_client import GeminiBrain

settings = Settings()
setup_logging(settings)
logger = logging.getLogger("api.webhooks")

app = FastAPI(title="Autonomous Growth Engine — Meta Webhooks", version="1.0.0")


def _get_bot() -> CommunityBot:
    db = VideoBrainDB(settings.db_path)
    brain = GeminiBrain(api_key=settings.gemini_api_key, model=settings.gemini_model)
    return CommunityBot(settings=settings, db=db, brain=brain)


def _verify_signature(raw_body: bytes, signature_header: str | None) -> None:
    if not settings.meta_app_secret:
        raise HTTPException(status_code=503, detail="Configure META_APP_SECRET first.")
    if not signature_header or not signature_header.startswith("sha256="):
        raise HTTPException(status_code=403, detail="Missing or malformed X-Hub-Signature-256 header.")
    expected = hmac.new(
        settings.meta_app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    provided = signature_header.split("=", 1)[1]
    if not hmac.compare_digest(expected, provided):
        raise HTTPException(status_code=403, detail="Invalid webhook signature.")


def _process_fb_comment(comment_id: str, author: str, text: str) -> None:
    try:
        bot = _get_bot()
        bot.handle_incoming_event(
            platform="facebook",
            interaction_type="comment",
            external_id=comment_id,
            author=author,
            user_text=text,
            respect_delay=True,
        )
    except Exception as exc:
        logger.exception("Background FB comment handler failed (%s): %s", comment_id, exc)


def _process_fb_dm(message_id: str, sender_psid: str, text: str) -> None:
    try:
        bot = _get_bot()
        bot.handle_incoming_event(
            platform="facebook",
            interaction_type="dm",
            external_id=message_id,
            author=f"PSID:{sender_psid}",
            user_text=text,
            recipient_id=sender_psid,
            respect_delay=True,
        )
    except Exception as exc:
        logger.exception("Background FB DM handler failed (%s): %s", message_id, exc)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "dry_run": settings.dry_run, "db_path": str(settings.db_path)}


@app.get("/webhook", response_class=PlainTextResponse)
def verify_meta_webhook(
    hub_mode: str = Query(..., alias="hub.mode"),
    hub_verify_token: str = Query(..., alias="hub.verify_token"),
    hub_challenge: str = Query(..., alias="hub.challenge"),
) -> str:
    """Meta Graph API Webhook verification handshake."""
    if hub_mode == "subscribe" and hub_verify_token not in ("", "change_me_verify_token") and hub_verify_token == settings.meta_webhook_verify_token:
        logger.info("Meta webhook verified successfully.")
        return hub_challenge
    logger.warning("Meta webhook verification failed (token mismatch).")
    raise HTTPException(status_code=403, detail="Verification token mismatch.")


@app.post("/webhook")
async def receive_meta_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
) -> dict[str, Any]:
    """Receive real-time Facebook Page comment and Messenger DM events."""
    raw_body = await request.body()
    _verify_signature(raw_body, x_hub_signature_256)
    payload: dict[str, Any] = await request.json()

    queued = 0
    for entry in payload.get("entry", []):
        # 1. Page feed comments
        for change in entry.get("changes", []):
            if change.get("field") != "feed":
                continue
            val = change.get("value") or {}
            if val.get("item") == "comment" and val.get("verb") == "add":
                comment_id = str(val.get("comment_id") or "")
                sender = val.get("from") or {}
                if settings.fb_page_id and str(sender.get("id")) == settings.fb_page_id:
                    continue  # Ignore our own page replies
                message = str(val.get("message") or "").strip()
                if comment_id and message:
                    background_tasks.add_task(
                        _process_fb_comment,
                        comment_id,
                        str(sender.get("name") or "Viewer"),
                        message,
                    )
                    queued += 1

        # 2. Messenger DMs
        for msg_event in entry.get("messaging", []):
            sender_id = str((msg_event.get("sender") or {}).get("id") or "")
            msg = msg_event.get("message") or {}
            if msg.get("is_echo") or not sender_id or sender_id == settings.fb_page_id:
                continue
            mid = str(msg.get("mid") or "")
            text = str(msg.get("text") or "").strip()
            if mid and text:
                background_tasks.add_task(_process_fb_dm, mid, sender_id, text)
                queued += 1

    return {"status": "received", "queued_events": queued}
