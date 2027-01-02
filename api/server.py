"""Unified FastAPI Production Server combining Meta Webhooks (/webhook) and Edge Assistant (/voice/*)."""

from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse
from modules.legal_pages import (
    render_data_deletion,
    render_privacy_policy,
    render_terms_and_conditions,
)
from modules.tolet24_assistant import (
    ToLet24Client,
    invalidate_tolet24_catalog_cache,
    record_tolet24_webhook_event,
    verify_tolet24_webhook_signature,
)

from api.fb_webhook import receive_webhook, verify_webhook
from api.voice_api import (
    add_memory_fact,
    add_spy_channel,
    api_ack_alert,
    api_add_knowledge,
    api_add_ledger,
    api_delete_knowledge,
    api_delete_ledger,
    api_download_report,
    api_generate_weekly_report,
    api_integrations_health,
    api_integrations_status,
    api_list_alerts,
    api_list_bookings,
    api_list_knowledge,
    api_list_ledger,
    api_list_whatsapp_leads,
    api_publish_instagram,
    api_publish_tiktok,
    api_recent_videos,
    api_scan_alerts,
    api_search_knowledge,
    api_send_whatsapp,
    api_test_all_integrations,
    api_youtube_oauth_callback,
    api_youtube_oauth_start,
    api_youtube_resolve,
    api_youtube_status,
    check_due_reminders,
    complete_reminder_api,
    create_client_proposal_action,
    create_fb_post_action,
    create_reminder,
    delete_executive_action,
    delete_memory_fact,
    delete_reminder_api,
    delete_spy_channel,
    list_executive_actions,
    list_memory_facts,
    list_reminders,
    list_spy_channels,
    list_spy_outliers,
    live_voice_page,
    publish_action_to_fb,
    pwa_icon,
    pwa_manifest,
    pwa_service_worker,
    receive_whatsapp_webhook,
    run_spy_ab_test,
    scan_spy_channels,
    send_action_to_telegram,
    serve_output_media,
    serve_voice_audio,
    update_executive_action,
    verify_whatsapp_webhook,
    voice_chat,
    voice_chat_audio_stream,
    voice_chat_stream,
    voice_chat_text,
    voice_chat_vision,
    voice_daily_briefing,
    voice_health,
    voice_live_ws,
)
from config.settings import Settings, setup_logging

settings = Settings()
setup_logging(settings)

app = FastAPI(
    title="Edge Assistant & Autonomous Growth Engine — Unified API",
    version="1.0.0",
)

from api.security import install
install(app)
from api.assistant_controls import router as assistant_router
for route in assistant_router.routes:
    app.add_api_route(route.path,route.endpoint,methods=list(route.methods))

_cors_origins = [url.strip() for url in os.getenv("CORS_ORIGINS", "").split(",") if url.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins if _cors_origins else ["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
@app.get("/health")
def root_health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "edge-growth-unified-api",
        "endpoints": [
            "/health",
            "/live",
            "/manifest.webmanifest",
            "/sw.js",
            "/webhook",
            "/webhook/whatsapp",
            "/voice/health",
            "/voice/live/ws",
            "/voice/chat_stream",
            "/voice/chat_audio_stream",
            "/voice/chat_vision",
            "/voice/memory",
            "/voice/reminders",
            "/voice/briefing",
            "/voice/actions",
            "/spy/channels",
            "/spy/scan",
            "/spy/ab_test",
            "/publish/instagram",
            "/publish/tiktok",
            "/whatsapp/leads",
            "/reports/ledger",
            "/reports/weekly/generate",
            "/bookings",
            "/integrations/status",
            "/integrations/health",
            "/integrations/test_all",
            "/media/recent_videos",
            "/knowledge",
            "/knowledge/search",
            "/voice/alerts",
            "/youtube/resolve",
            "/youtube/status",
            "/auth/youtube/start",
        ],
    }


# Meta Facebook Page & Messenger Webhooks
app.add_api_route("/webhook", verify_webhook, methods=["GET"], response_class=PlainTextResponse)
app.add_api_route("/webhook", receive_webhook, methods=["POST"])

# Bidirectional Bangla Edge Assistant Voice API & Full-Screen Live UI
app.add_api_route("/live", live_voice_page, methods=["GET"])
app.add_api_route("/voice/health", voice_health, methods=["GET"])
app.add_api_route("/voice/chat", voice_chat, methods=["POST"])
app.add_api_route("/voice/chat_text", voice_chat_text, methods=["POST"])
app.add_api_route("/voice/chat_stream", voice_chat_stream, methods=["POST"])
app.add_api_route("/voice/chat_audio_stream", voice_chat_audio_stream, methods=["POST"])
app.add_api_route("/voice/chat_vision", voice_chat_vision, methods=["POST"])
app.add_api_route("/voice/memory", list_memory_facts, methods=["GET"])
app.add_api_route("/voice/memory", add_memory_fact, methods=["POST"])
app.add_api_route("/voice/memory/{fact_id}", delete_memory_fact, methods=["DELETE"])
app.add_api_route("/voice/reminders", list_reminders, methods=["GET"])
app.add_api_route("/voice/reminders", create_reminder, methods=["POST"])
app.add_api_route("/voice/reminders/check_due", check_due_reminders, methods=["POST"])
app.add_api_route("/voice/reminders/{reminder_id}/done", complete_reminder_api, methods=["POST"])
app.add_api_route("/voice/reminders/{reminder_id}", delete_reminder_api, methods=["DELETE"])
app.add_api_route("/voice/briefing", voice_daily_briefing, methods=["POST"])
app.add_api_route("/voice/actions", list_executive_actions, methods=["GET"])
app.add_api_route("/voice/actions/{deliverable_id}", update_executive_action, methods=["PUT"])
app.add_api_route("/voice/actions/fb_post", create_fb_post_action, methods=["POST"])
app.add_api_route("/voice/actions/proposal", create_client_proposal_action, methods=["POST"])
app.add_api_route("/voice/actions/{deliverable_id}/publish_fb", publish_action_to_fb, methods=["POST"])
app.add_api_route("/voice/actions/{deliverable_id}/telegram", send_action_to_telegram, methods=["POST"])
app.add_api_route("/voice/actions/{deliverable_id}", delete_executive_action, methods=["DELETE"])
app.add_api_route("/spy/channels", list_spy_channels, methods=["GET"])
app.add_api_route("/spy/channels", add_spy_channel, methods=["POST"])
app.add_api_route("/spy/channels/{comp_id}", delete_spy_channel, methods=["DELETE"])
app.add_api_route("/spy/scan", scan_spy_channels, methods=["POST"])
app.add_api_route("/spy/outliers", list_spy_outliers, methods=["GET"])
app.add_api_route("/spy/ab_test", run_spy_ab_test, methods=["POST"])
app.add_api_route("/media/output/{filename:path}", serve_output_media, methods=["GET"])
app.add_api_route("/media/recent_videos", api_recent_videos, methods=["GET"])
app.add_api_route("/publish/instagram", api_publish_instagram, methods=["POST"])
app.add_api_route("/publish/tiktok", api_publish_tiktok, methods=["POST"])
app.add_api_route("/whatsapp/leads", api_list_whatsapp_leads, methods=["GET"])
app.add_api_route("/whatsapp/send", api_send_whatsapp, methods=["POST"])
app.add_api_route("/webhook/whatsapp", verify_whatsapp_webhook, methods=["GET"])
app.add_api_route("/webhook/whatsapp", receive_whatsapp_webhook, methods=["POST"])
app.add_api_route("/reports/ledger", api_list_ledger, methods=["GET"])
app.add_api_route("/reports/ledger", api_add_ledger, methods=["POST"])
app.add_api_route("/reports/ledger/{entry_id}", api_delete_ledger, methods=["DELETE"])
app.add_api_route("/reports/weekly/generate", api_generate_weekly_report, methods=["POST"])
app.add_api_route("/reports/download/{filename}", api_download_report, methods=["GET"])
app.add_api_route("/bookings", api_list_bookings, methods=["GET"])
app.add_api_route("/integrations/status", api_integrations_status, methods=["GET"])
app.add_api_route("/integrations/health", api_integrations_health, methods=["GET"])
app.add_api_route("/integrations/test_all", api_test_all_integrations, methods=["POST"])
app.add_api_route("/knowledge", api_list_knowledge, methods=["GET"])
app.add_api_route("/knowledge", api_add_knowledge, methods=["POST"])
app.add_api_route("/knowledge/{doc_id}", api_delete_knowledge, methods=["DELETE"])
app.add_api_route("/knowledge/search", api_search_knowledge, methods=["GET"])
app.add_api_route("/voice/alerts", api_list_alerts, methods=["GET"])
app.add_api_route("/voice/alerts/{alert_id}/ack", api_ack_alert, methods=["POST"])
app.add_api_route("/voice/alerts/scan", api_scan_alerts, methods=["POST"])
app.add_api_route("/youtube/resolve", api_youtube_resolve, methods=["GET"])
app.add_api_route("/youtube/status", api_youtube_status, methods=["GET"])
app.add_api_route("/auth/youtube/start", api_youtube_oauth_start, methods=["GET"])
app.add_api_route("/auth/youtube/callback", api_youtube_oauth_callback, methods=["GET"])
app.add_api_route("/manifest.webmanifest", pwa_manifest, methods=["GET"])
app.add_api_route("/sw.js", pwa_service_worker, methods=["GET"])
app.add_api_route("/pwa/{icon_name}", pwa_icon, methods=["GET"])
app.add_api_route("/voice/audio/{filename}", serve_voice_audio, methods=["GET"])
app.add_api_websocket_route("/voice/live/ws", voice_live_ws)


from api.task_api import router as task_router
for _tr in task_router.routes:
    app.add_api_route(_tr.path, _tr.endpoint, methods=list(_tr.methods))

from api.hybrid_studio_api import router as hybrid_studio_router
for _hr in hybrid_studio_router.routes:
    app.add_api_route(_hr.path, _hr.endpoint, methods=list(_hr.methods))


@app.get("/privacy", response_class=HTMLResponse)
def privacy_policy_page() -> HTMLResponse:
    return HTMLResponse(render_privacy_policy())


@app.get("/terms", response_class=HTMLResponse)
def terms_page() -> HTMLResponse:
    return HTMLResponse(render_terms_and_conditions())


@app.get("/data-deletion", response_class=HTMLResponse)
def data_deletion_page() -> HTMLResponse:
    return HTMLResponse(render_data_deletion())


@app.post("/webhook/tolet24")
async def receive_tolet24_webhook(
    request: Request,
    x_tolet24_signature: str | None = Header(default=None, alias="X-Tolet24-Signature"),
) -> dict[str, Any]:
    """Receive real-time ToLet24 listing/unit webhooks with HMAC-SHA256 verification."""
    from config.settings import live_settings
    cfg = live_settings()
    if not cfg.tolet24_webhook_secret:
        raise HTTPException(status_code=503, detail="TOLET24_WEBHOOK_SECRET is not configured.")
    raw_body = await request.body()
    if not verify_tolet24_webhook_signature(raw_body, x_tolet24_signature, cfg.tolet24_webhook_secret):
        raise HTTPException(status_code=403, detail="Invalid X-Tolet24-Signature.")
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Expected a webhook object.")
    event_name = str(payload.get("event") or payload.get("type") or "unknown")
    event_id = record_tolet24_webhook_event(cfg.db_path, event_name, raw_body.decode("utf-8", errors="replace"))
    invalidate_tolet24_catalog_cache()
    return {"status": "received", "event_id": event_id, "event": event_name}


@app.post("/tolet24/register_webhook")
def register_tolet24_webhook(callback_url: str = "") -> dict[str, Any]:
    """Register this assistant's /webhook/tolet24 endpoint with the ToLet24 Edge API."""
    from config.settings import live_settings
    cfg = live_settings()
    target_url = callback_url.strip() or (
        f"{cfg.public_base_url.rstrip('/')}/webhook/tolet24" if cfg.public_base_url else "https://assistent.edgetec.org/webhook/tolet24"
    )
    client = ToLet24Client(base_url=cfg.tolet24_api_base, api_key=cfg.tolet24_api_key, env=cfg.tolet24_env)
    return client.register_webhook(target_url)


@app.on_event("startup")
async def start_worker_monitor():
    import asyncio
    from config.settings import live_settings
    from modules.operations import Ops

    def check():
        import time
        ops = Ops(live_settings())
        with ops.db() as db:
            row = db.execute("SELECT value FROM ops_state WHERE key='heartbeat'").fetchone()
        offline = not row or time.time() - float(row[0]) > 60
        ops.check_incidents({"Worker": "Worker heartbeat missing" if offline else None})

    async def watch():
        while True:
            await asyncio.sleep(60)
            try:
                await asyncio.to_thread(check)
            except Exception:
                import logging
                logging.exception("Worker monitor failed")

    app.state.worker_monitor = asyncio.create_task(watch())


@app.on_event("shutdown")
async def stop_worker_monitor():
    import asyncio
    task = getattr(app.state, "worker_monitor", None)
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@app.on_event("startup")
def _warm_tolet24_catalog_on_startup() -> None:
    """Pre-warm ToLet24 lifetime catalog in background so the very first voice command responds in <2ms."""
    import threading
    from config.settings import live_settings

    def _warm() -> None:
        try:
            cfg = live_settings()
            if cfg.tolet24_fb_assistant and cfg.tolet24_api_base and cfg.tolet24_api_key:
                ToLet24Client(
                    base_url=cfg.tolet24_api_base,
                    api_key=cfg.tolet24_api_key,
                    env=cfg.tolet24_env,
                    search_url=cfg.tolet24_search_url,
                ).fetch_lifetime_catalog(force_refresh=True)
        except Exception:
            pass

    threading.Thread(target=_warm, daemon=True).start()
