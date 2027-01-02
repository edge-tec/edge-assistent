"""FastAPI backend for the Bidirectional Bangla Voice Assistant."""

from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Header, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from typing import Annotated
from starlette.concurrency import run_in_threadpool

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

from config.settings import Settings, setup_logging, live_settings as _live_settings
from database.db import VideoBrainDB
from modules.assistant_state import AssistantState
from modules import owner_voice, access
from modules.bangla_dialogue import history_item
from modules.voice_agent import VOICE_CACHE_DIR, BanglaVoiceAgent, cleanup_old_audio


class TextVoiceRequest(BaseModel):
    text: str
    speak: bool = True
    session_id: str = "live"
    voice: str = "bn-BD-NabanitaNeural"
    rate: str = "+4%"


class MemoryItemRequest(BaseModel):
    category: str = "photo_studio"
    fact_key: NonEmpty
    fact_value: NonEmpty


class ReminderCreateRequest(BaseModel):
    title: NonEmpty
    due_at: str = ""
    category: str = "work"
    priority: str = "normal"


class BriefingRequest(BaseModel):
    session_id: str = "live"
    voice: str = "bn-BD-NabanitaNeural"
    rate: str = "+4%"


class FacebookPostActionRequest(BaseModel):
    topic: str
    offer_details: str = ""
    publish_now: bool = False
    voice: str = "bn-BD-NabanitaNeural"
    rate: str = "+4%"


class ClientProposalActionRequest(BaseModel):
    client_name: str = ""
    service_type: str
    package_or_budget: str = ""
    voice: str = "bn-BD-NabanitaNeural"
    rate: str = "+4%"


class DraftUpdateRequest(BaseModel):
    title: str
    content: str


class CompetitorCreateRequest(BaseModel):
    platform: str = "youtube"
    channel_ref: str
    name: str = ""
    niche: str = ""


class ABTestRequest(BaseModel):
    topic: str
    title_a: str
    thumb_a: str = ""
    title_b: str
    thumb_b: str = ""
    platform: str = "youtube"


class InstagramPublishRequest(BaseModel):
    video_path: str
    caption: str
    public_video_url: str = ""
    share_to_feed: bool = True


class TikTokPublishRequest(BaseModel):
    video_path: str
    caption: str
    privacy_level: str = "PUBLIC_TO_EVERYONE"


class WhatsAppSendRequest(BaseModel):
    to_phone: str
    text: str


class LedgerEntryRequest(BaseModel):
    entry_type: str = "income"
    category: str = "photo_studio"
    amount: float
    note: str = ""
    entry_date: str = ""


class WeeklyReportRequest(BaseModel):
    days: int = Field(default=7, ge=1, le=3650)
    send_telegram: bool = False
    voice: str = "bn-BD-NabanitaNeural"

settings = Settings()
setup_logging(settings)
logger = logging.getLogger("api.voice_api")

app = FastAPI(title="Edge Assistant — Bidirectional Bangla Voice API", version="1.0.0")

from api.security import install
install(app)
from api.assistant_controls import router as assistant_router
for route in assistant_router.routes:
    app.add_api_route(route.path,route.endpoint,methods=list(route.methods))

# In-memory short conversation history keyed by session_id (last 5 turns kept per session)
_SESSION_HISTORY: dict[str, list[dict[str, str]]] = {}


def _get_agent() -> BanglaVoiceAgent:
    live_settings = _live_settings()
    db = VideoBrainDB(live_settings.db_path)
    return BanglaVoiceAgent(settings=live_settings, db=db, cache_dir=VOICE_CACHE_DIR)


@app.post("/voice/chat_stream")
async def voice_chat_stream(req: TextVoiceRequest) -> StreamingResponse:
    """Real-time NDJSON sentence-by-sentence audio stream (starts speaking in ~1.5-2.5s)."""
    user_text = req.text.strip()
    if not user_text:
        raise HTTPException(status_code=400, detail="Text cannot be empty.")

    history = list(_SESSION_HISTORY.get(req.session_id, []))
    agent = await run_in_threadpool(_get_agent)

    def _gen():
        full_reply = ""
        actions = []
        sent_done = False
        try:
            for event in agent.stream_turn(
                transcript=user_text,
                speak=req.speak,
                history=history,
                voice_override=req.voice,
                rate=req.rate,
            ):
                if event.get("type") == "done":
                    sent_done = True
                    actions = event.get("actions", [])
                    full_reply = event.get("full_reply", "") if event.get("provider") not in ("interrupted", "unavailable") else ""
                yield (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
        except Exception as exc:
            logger.exception("Voice text stream failed: %s", exc)
            err_msg = "বস, একটু সংযোগে সমস্যা হয়েছিল—আবার বলুন, আমি শুনছি।"
            yield (json.dumps({"type": "text", "text": err_msg, "provider": "unavailable"}, ensure_ascii=False) + "\n").encode("utf-8")
            yield (json.dumps({"type": "done", "full_reply": err_msg, "provider": "unavailable", "transcript": user_text, "actions": []}, ensure_ascii=False) + "\n").encode("utf-8")
            sent_done = True
        finally:
            if not sent_done:
                yield (json.dumps({"type": "done", "full_reply": full_reply, "provider": "unavailable", "transcript": user_text, "actions": actions}, ensure_ascii=False) + "\n").encode("utf-8")

        if full_reply:
            history.append(history_item(user_text, full_reply, actions))
            _SESSION_HISTORY[req.session_id] = history[-10:]

    return StreamingResponse(
        _gen(),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


async def _check_speaker(audio, pin, proof=None):
    from modules.speaker_encoder import MAX_BYTES, UnclearVoice
    data = await audio.read(MAX_BYTES+1)
    if not data or len(data)>MAX_BYTES:
        raise HTTPException(400,"খালি বা অতিরিক্ত বড় রেকর্ডিং।")
    cfg = _live_settings()
    if os.getenv("EDGE_CLOUD_RUNTIME") == "1" and not owner_voice.enabled(cfg):
        raise HTTPException(403,"ড্যাশবোর্ডে কণ্ঠ নিবন্ধন করুন অথবা Voice settings থেকে অতিথির প্রশ্ন বেছে নিন।")
    if access.task_session() and not owner_voice.guard_required(cfg):
        return data
    try:
        sample = await proof.read(MAX_BYTES+1) if proof else None
        await run_in_threadpool(owner_voice.verify_turn, cfg, data, pin, sample)
    except owner_voice.Challenge as exc:
        raise HTTPException(428,{"challenge":str(exc)}) from None
    except owner_voice.OwnerRequired as exc:
        raise HTTPException(403 if pin else 428, str(exc)) from None
    except UnclearVoice as exc:
        raise HTTPException(422,str(exc)) from None
    except Exception:
        logger.exception("Speaker verification unavailable")
        raise HTTPException(503,"কণ্ঠ যাচাই করা যাচ্ছে না। অনুরোধ বন্ধ রাখা হয়েছে।") from None
    return data


async def _voice_input(blob, mime, recognition, clean):
    from modules.voice_personal import prepare_turn
    try:
        return await run_in_threadpool(prepare_turn,blob,mime,recognition,clean)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None
    except RuntimeError:
        raise HTTPException(503,"সার্ভারের বাংলা Whisper চালু নেই বা ব্যস্ত। অডিও অন্য সেবায় পাঠানো হয়নি।") from None


@app.post("/voice/chat_audio_stream")
async def voice_chat_audio_stream(
    audio: UploadFile = File(...),
    session_id: str = Form(default="live"),
    voice: str = Form(default="bn-BD-NabanitaNeural"),
    rate: str = Form(default="+10%"),
    owner_pin: str = Form(default=""),
    proof: UploadFile | None = File(default=None),
    recognition: str = Form(default="auto"),
    clean_noise: bool = Form(default=False),
) -> StreamingResponse:
    """Real-time NDJSON audio-in -> sentence-by-sentence Bangla audio-out stream."""
    audio_bytes = await _check_speaker(audio, owner_pin, proof)
    mime_type = audio.content_type or "audio/webm"
    voice_input = await _voice_input(audio_bytes,mime_type,recognition,clean_noise)
    history = list(_SESSION_HISTORY.get(session_id, []))
    agent = await run_in_threadpool(_get_agent)

    def _gen():
        full_reply = ""
        actions = []
        question = "(ভয়েস মেসেজ)"
        sent_done = False
        try:
            for event in agent.stream_turn(
                **voice_input,
                history=history,
                voice_override=voice,
                rate=rate,
            ):
                if event.get("type") == "done":
                    sent_done = True
                    question = event.get("transcript") or "(ভয়েস মেসেজ)"
                    actions = event.get("actions", [])
                    full_reply = event.get("full_reply", "") if event.get("provider") not in ("interrupted", "unavailable") else ""
                yield (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
        except Exception as exc:
            logger.exception("Voice audio stream failed: %s", exc)
            err_msg = "বস, একটু সংযোগে সমস্যা হয়েছিল—আবার বলুন, আমি শুনছি।"
            yield (json.dumps({"type": "text", "text": err_msg, "provider": "unavailable"}, ensure_ascii=False) + "\n").encode("utf-8")
            yield (json.dumps({"type": "done", "full_reply": err_msg, "provider": "unavailable", "transcript": question, "actions": []}, ensure_ascii=False) + "\n").encode("utf-8")
            sent_done = True
        finally:
            if not sent_done:
                yield (json.dumps({"type": "done", "full_reply": full_reply, "provider": "unavailable", "transcript": question, "actions": actions}, ensure_ascii=False) + "\n").encode("utf-8")

        if full_reply:
            history.append(history_item(question, full_reply, actions))
            _SESSION_HISTORY[session_id] = history[-10:]

    return StreamingResponse(
        _gen(),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


@app.post("/voice/chat_text")
def voice_chat_text(req: TextVoiceRequest) -> dict[str, Any]:
    """Ultra-fast real-time text turn returning spoken studio Bangla audio + latency_ms."""
    user_text = req.text.strip()
    if not user_text:
        raise HTTPException(status_code=400, detail="Text cannot be empty.")

    history = _SESSION_HISTORY.get(req.session_id, [])
    try:
        agent = _get_agent()
        result = agent.respond_to_text(
            transcript=user_text,
            history=history,
            generate_audio=req.speak,
            voice_override=req.voice,
            rate=req.rate,
        )
    except Exception as exc:
        logger.exception("Live voice text turn failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    history.append(history_item(result.transcript,result.reply_text,result.actions_triggered))
    _SESSION_HISTORY[req.session_id] = history[-10:]

    audio_url: str | None = None
    audio_base64: str | None = None
    if result.audio_path and result.audio_path.exists():
        audio_url = f"/voice/audio/{result.audio_path.name}"
        audio_base64 = base64.b64encode(result.audio_path.read_bytes()).decode("utf-8")

    return {
        "session_id": req.session_id,
        "transcript": result.transcript,
        "reply_text": result.reply_text,
        "actions_triggered": result.actions_triggered,
        "audio_url": audio_url,
        "audio_base64": audio_base64,
        "audio_mime": result.audio_mime,
        "latency_ms": result.latency_ms,
    }


@app.get("/voice/memory")
def list_memory_facts() -> dict[str, Any]:
    """List all permanently saved business & photo studio facts."""
    from modules.memory_store import AssistantMemoryStore

    store = AssistantMemoryStore(_live_settings().db_path)
    return {"facts": store.list_facts(limit=50)}


@app.post("/voice/memory")
def add_memory_fact(req: MemoryItemRequest, x_owner_pin: str = Header("")) -> dict[str, Any]:
    """Save or update a permanent business/photo-studio fact."""
    from modules.memory_store import AssistantMemoryStore

    cfg=_live_settings()
    if not access.task_session() and owner_voice.enabled(cfg):
        if not x_owner_pin:
            raise HTTPException(428,"তথ্য সেভ করতে মালিকের PIN দিন।")
        confirm_sensitive(x_owner_pin)
    store = AssistantMemoryStore(cfg.db_path)
    try:
        saved = store.remember(req.category, req.fact_key, req.fact_value)
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from None
    return {"status": "saved", "fact": saved}


def confirm_sensitive(x_owner_pin: str = Header("")):
    if access.task_session():
        return
    try:
        owner_voice.require_action(_live_settings(),x_owner_pin)
    except owner_voice.OwnerRequired as exc:
        raise HTTPException(403,str(exc)) from None


@app.delete("/voice/memory/{fact_id}")
def delete_memory_fact(fact_id: int, x_owner_pin: str = Header("")) -> dict[str, Any]:
    confirm_sensitive(x_owner_pin)
    """Delete a saved memory fact by ID."""
    from modules.memory_store import AssistantMemoryStore

    store = AssistantMemoryStore(_live_settings().db_path)
    store.delete_fact(fact_id)
    return {"status": "deleted", "id": fact_id}


@app.get("/voice/reminders")
def list_reminders(status: str = "pending") -> dict[str, Any]:
    """List smart reminders from SQLite (pending or all)."""
    from modules.reminders_store import ReminderStore

    store = ReminderStore(_live_settings().db_path)
    items = store.list_reminders(status=status, limit=50)
    return {"reminders": items, "pending_count": len([r for r in items if r.get("status") == "pending"])}


@app.post("/voice/reminders")
def create_reminder(req: ReminderCreateRequest) -> dict[str, Any]:
    """Create a new smart reminder from UI or external automation."""
    from modules.reminders_store import ReminderStore

    store = ReminderStore(_live_settings().db_path)
    saved = store.add_reminder(
        title=req.title,
        due_at=req.due_at,
        category=req.category,
        priority=req.priority,
    )
    return {"status": "scheduled", "reminder": saved}


@app.post("/voice/reminders/{reminder_id}/done")
def complete_reminder_api(reminder_id: int) -> dict[str, Any]:
    """Mark a reminder as completed."""
    from modules.reminders_store import ReminderStore

    store = ReminderStore(_live_settings().db_path)
    store.mark_done(reminder_id)
    return {"status": "done", "id": reminder_id}


@app.delete("/voice/reminders/{reminder_id}")
def delete_reminder_api(reminder_id: int, x_owner_pin: str = Header("")) -> dict[str, Any]:
    confirm_sensitive(x_owner_pin)
    """Delete a reminder by ID."""
    from modules.reminders_store import ReminderStore

    store = ReminderStore(_live_settings().db_path)
    store.delete_reminder(reminder_id)
    return {"status": "deleted", "id": reminder_id}


@app.post("/voice/reminders/check_due")
def check_due_reminders(req: BriefingRequest) -> dict[str, Any]:
    """Proactive poller: returns spoken Bangladeshi Bangla alerts for any newly due reminders."""
    from modules.reminders_store import ReminderStore

    store = ReminderStore(_live_settings().db_path)
    due_items = store.get_due_unnotified()
    if not due_items:
        return {"alerts": []}

    agent = _get_agent()
    alerts: list[dict[str, Any]] = []
    for item in due_items[:3]:
        with store.spoken_alert(item["id"]) as token:
            if not token:
                continue
            try:
                alert_text, audio_b64 = agent.synthesize_reminder_alert(
                    item,voice_override=req.voice,rate=req.rate)
            except Exception:
                logger.warning("Reminder synthesis unavailable for id=%s",item["id"])
                continue
            if not store.mark_notified(item["id"],token):
                continue
        alerts.append(
            {
                "id": item["id"],
                "title": item["title"],
                "due_at": item["due_at"],
                "category": item["category"],
                "alert_text": alert_text,
                "audio_base64": audio_b64,
            }
        )
    return {"alerts": alerts}


@app.post("/voice/briefing")
def voice_daily_briefing(req: BriefingRequest) -> dict[str, Any]:
    """Generate and speak the live Proactive Daily Executive Briefing in Bangladeshi Bangla."""
    history = _SESSION_HISTORY.get(req.session_id, [])
    try:
        agent = _get_agent()
        result = agent.generate_daily_briefing(voice_override=req.voice, rate=req.rate)
    except Exception as exc:
        logger.exception("Daily briefing failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    history.append(history_item(result.transcript,result.reply_text,result.actions_triggered))
    _SESSION_HISTORY[req.session_id] = history[-10:]

    audio_b64 = ""
    if result.audio_path and result.audio_path.exists():
        audio_b64 = base64.b64encode(result.audio_path.read_bytes()).decode("utf-8")

    return {
        "transcript": result.transcript,
        "reply_text": result.reply_text,
        "actions_triggered": result.actions_triggered,
        "audio_base64": audio_b64,
        "latency_ms": result.latency_ms,
    }


@app.get("/voice/actions")
def list_executive_actions(action_type: str = "all", q: str = "") -> dict[str, Any]:
    """List saved Executive Deliverables / Drafts Folder items with real-time metadata."""
    from modules.executive_actions import DRAFTS_DIR, ExecutiveActionEngine

    engine = ExecutiveActionEngine(settings=_live_settings())
    items = engine.list_deliverables(limit=100, action_type=action_type, query=q)
    return {"deliverables": items, "count": len(items), "drafts_dir": str(DRAFTS_DIR)}


@app.put("/voice/actions/{deliverable_id}")
def update_executive_action(deliverable_id: int, req: DraftUpdateRequest) -> dict[str, Any]:
    """Update a saved draft's title and content in both SQLite and drafts/*.md."""
    from modules.executive_actions import ExecutiveActionEngine

    engine = ExecutiveActionEngine(settings=_live_settings())
    try:
        updated = engine.update_deliverable(deliverable_id, req.title, req.content)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"status": "updated", "deliverable": updated}


@app.post("/voice/actions/fb_post")
def create_fb_post_action(req: FacebookPostActionRequest) -> dict[str, Any]:
    """Generate a Bangladeshi Bangla Facebook Page offer post (and optionally publish live)."""
    from modules.executive_actions import ExecutiveActionEngine
    from modules.voice_agent import EdgeBanglaTTS

    live_settings = _live_settings()
    engine = ExecutiveActionEngine(settings=live_settings)
    saved = engine.draft_facebook_offer_post(
        topic=req.topic,
        offer_details=req.offer_details,
        publish_now=False,
    )
    if req.publish_now:
        return AssistantState(live_settings.db_path).draft(live_settings,"facebook",saved["id"])
    spoken = (
        f"বস, আপনার ফেসবুক অফার পোস্ট তৈরি হয়ে গেছে। {saved['title']}। "
        + (
            "এটি সরাসরি আপনার ফেসবুক পেজে পাবলিশ করা হয়েছে।"
            if saved.get("status") == "published"
            else "এক্সিকিউটিভ অ্যাকশন প্যানেল থেকে এক ক্লিকেই কপি বা ফেসবুকে পাবলিশ করতে পারবেন।"
        )
    )
    audio_b64 = ""
    try:
        tts = EdgeBanglaTTS(voice=req.voice if req.voice.startswith(("bn-", "en-")) else "bn-BD-NabanitaNeural", rate=req.rate)
        out = tts.synthesize(spoken, VOICE_CACHE_DIR / f"act_{saved['id']}", voice_override=req.voice, rate=req.rate)
        audio_b64 = base64.b64encode(out.read_bytes()).decode("utf-8")
        out.unlink(missing_ok=True)
    except Exception:
        pass
    return {"deliverable": saved, "reply_text": spoken, "audio_base64": audio_b64}


@app.post("/voice/actions/proposal")
def create_client_proposal_action(req: ClientProposalActionRequest) -> dict[str, Any]:
    """Generate a polished Bangladeshi Bangla WhatsApp/Messenger client quotation & proposal."""
    from modules.executive_actions import ExecutiveActionEngine
    from modules.voice_agent import EdgeBanglaTTS

    live_settings = _live_settings()
    engine = ExecutiveActionEngine(settings=live_settings)
    saved = engine.draft_client_proposal(
        client_name=req.client_name,
        service_type=req.service_type,
        package_or_budget=req.package_or_budget,
    )
    spoken = (
        f"জি স্যার, {req.client_name or 'আপনার ক্লায়েন্টের'} জন্য প্রফেশনাল কোটেশন এবং প্রপোজাল তৈরি করে সেভ করেছি। "
        "এক্সিকিউটিভ অ্যাকশন প্যানেল থেকে এক ক্লিকেই কপি করে হোয়াটসঅ্যাপ বা মেসেঞ্জারে পাঠাতে পারবেন।"
    )
    audio_b64 = ""
    try:
        tts = EdgeBanglaTTS(voice=req.voice if req.voice.startswith(("bn-", "en-")) else "bn-BD-NabanitaNeural", rate=req.rate)
        out = tts.synthesize(spoken, VOICE_CACHE_DIR / f"prop_{saved['id']}", voice_override=req.voice, rate=req.rate)
        audio_b64 = base64.b64encode(out.read_bytes()).decode("utf-8")
        out.unlink(missing_ok=True)
    except Exception:
        pass
    return {"deliverable": saved, "reply_text": spoken, "audio_base64": audio_b64}


@app.post("/voice/actions/{deliverable_id}/publish_fb")
def publish_action_to_fb(deliverable_id: int) -> dict[str, Any]:
    """Request one-time approval for Facebook delivery."""
    from modules.executive_actions import ExecutiveActionEngine

    cfg = _live_settings()
    try:
        return AssistantState(cfg.db_path).draft(cfg,"facebook",deliverable_id)
    except ValueError as exc:
        raise HTTPException(404,detail=str(exc)) from exc


@app.post("/voice/actions/{deliverable_id}/telegram")
def send_action_to_telegram(deliverable_id: int) -> dict[str, Any]:
    """Send a saved executive deliverable directly to the Boss's Telegram."""
    from modules.executive_actions import ExecutiveActionEngine

    cfg = _live_settings()
    try:
        return AssistantState(cfg.db_path).draft(cfg,"telegram",deliverable_id)
    except ValueError as exc:
        raise HTTPException(404,detail=str(exc)) from exc


@app.delete("/voice/actions/{deliverable_id}")
def delete_executive_action(deliverable_id: int, x_owner_pin: str = Header("")) -> dict[str, Any]:
    confirm_sensitive(x_owner_pin)
    """Delete a saved executive deliverable."""
    from modules.executive_actions import ExecutiveActionEngine

    engine = ExecutiveActionEngine(settings=_live_settings())
    engine.delete_deliverable(deliverable_id)
    return {"status": "deleted", "id": deliverable_id}


@app.get("/spy/channels")
def list_spy_channels() -> dict[str, Any]:
    from modules.trend_spy import TrendSpyEngine

    return {"channels": TrendSpyEngine(settings=_live_settings()).list_competitors()}


@app.post("/spy/channels")
def add_spy_channel(req: CompetitorCreateRequest) -> dict[str, Any]:
    from modules.trend_spy import TrendSpyEngine

    saved = TrendSpyEngine(settings=_live_settings()).add_competitor(
        platform=req.platform,
        channel_ref=req.channel_ref,
        name=req.name,
        niche=req.niche,
    )
    return {"status": "saved", "channel": saved}


@app.delete("/spy/channels/{comp_id}")
def delete_spy_channel(comp_id: int, x_owner_pin: str = Header("")) -> dict[str, Any]:
    confirm_sensitive(x_owner_pin)
    from modules.trend_spy import TrendSpyEngine

    TrendSpyEngine(settings=_live_settings()).delete_competitor(comp_id)
    return {"status": "deleted", "id": comp_id}


@app.post("/spy/scan")
def scan_spy_channels() -> dict[str, Any]:
    from modules.trend_spy import TrendSpyEngine

    return TrendSpyEngine(settings=_live_settings()).scan_all_competitors(max_outliers_per_channel=3)


@app.get("/spy/outliers")
def list_spy_outliers() -> dict[str, Any]:
    from modules.trend_spy import TrendSpyEngine

    return {"outliers": TrendSpyEngine(settings=_live_settings()).list_outliers(limit=30)}


@app.post("/spy/ab_test")
def run_spy_ab_test(req: ABTestRequest) -> dict[str, Any]:
    from modules.trend_spy import TrendSpyEngine

    return TrendSpyEngine(settings=_live_settings()).ab_test_variants(
        topic=req.topic,
        title_a=req.title_a,
        thumb_a=req.thumb_a,
        title_b=req.title_b,
        thumb_b=req.thumb_b,
        platform=req.platform,
    )


# ==============================================================================
# Multi-Platform Auto-Publisher (Instagram Reels + TikTok) & WhatsApp Cloud API
# ==============================================================================
@app.get("/media/output/{filename:path}")
def serve_output_media(filename: str) -> FileResponse:
    """Serve rendered MP4 videos publicly over HTTPS for Instagram Graph API Reels ingestion."""
    from modules.output_media import output_video

    root = _live_settings().output_dir.resolve()
    try:
        target = root / output_video(root, root / filename)
    except (ValueError, OSError, RuntimeError):
        raise HTTPException(status_code=404, detail="Video file not found.")
    media = "video/quicktime" if target.suffix.lower() == ".mov" else "video/mp4"
    return FileResponse(path=str(target), media_type=media, filename=target.name)


@app.get("/media/recent_videos")
def api_recent_videos(limit: int = 6) -> dict[str, Any]:
    """Return recent rendered videos from Video Folder for the Edge Assistant Pro home cards."""
    from modules.video_folder import list_review_videos

    s = _live_settings()
    db = VideoBrainDB(s.db_path)
    items = list_review_videos(settings=s, db=db)[: max(1, min(12, int(limit)))]
    return {"videos": items, "count": len(items)}


@app.post("/integrations/test_all")
def api_test_all_integrations() -> dict[str, Any]:
    """One-Click Test All APIs across Gemini, Pixabay, Pexels, YouTube, FB, IG, WA, Telegram & Bangla TTS."""
    from modules.integration_health import IntegrationHealthEngine

    return IntegrationHealthEngine(settings=_live_settings()).test_all_apis()


@app.get("/integrations/health")
def api_integrations_health() -> dict[str, Any]:
    """Return saved live integration status snapshots plus API quota & error telemetry."""
    from modules.integration_health import IntegrationHealthEngine

    eng = IntegrationHealthEngine(settings=_live_settings())
    return {
        "summary": eng.get_saved_snapshots(),
        "telemetry": eng.get_quota_and_error_report(),
    }


@app.post("/publish/instagram")
def api_publish_instagram(req: InstagramPublishRequest, x_owner_pin: str = Header("")) -> dict[str, Any]:
    confirm_sensitive(x_owner_pin)
    from modules.multi_publisher import MultiPlatformEngine

    return MultiPlatformEngine(settings=_live_settings()).publish_instagram_reel(
        video_path=req.video_path,
        caption=req.caption,
        public_video_url=req.public_video_url,
        share_to_feed=req.share_to_feed,
    )


@app.post("/publish/tiktok")
def api_publish_tiktok(req: TikTokPublishRequest, x_owner_pin: str = Header("")) -> dict[str, Any]:
    confirm_sensitive(x_owner_pin)
    from modules.multi_publisher import MultiPlatformEngine

    return MultiPlatformEngine(settings=_live_settings()).publish_tiktok_video(
        video_path=req.video_path,
        caption=req.caption,
        privacy_level=req.privacy_level,
    )


@app.get("/whatsapp/leads")
def api_list_whatsapp_leads() -> dict[str, Any]:
    from modules.multi_publisher import MultiPlatformEngine

    return {"leads": MultiPlatformEngine(settings=_live_settings()).list_whatsapp_leads(limit=50)}


@app.post("/whatsapp/send")
def api_send_whatsapp(req: WhatsAppSendRequest, x_owner_pin: str = Header("")) -> dict[str, Any]:
    confirm_sensitive(x_owner_pin)
    from modules.multi_publisher import MultiPlatformEngine

    return MultiPlatformEngine(settings=_live_settings()).send_whatsapp_message(req.to_phone, req.text)


@app.get("/webhook/whatsapp")
def verify_whatsapp_webhook(
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
) -> PlainTextResponse:
    """Meta WhatsApp Business Cloud API Webhook verification endpoint."""
    expected = _live_settings().whatsapp_verify_token
    if expected and expected != "edge_whatsapp_verify" and hub_mode == "subscribe" and hub_verify_token == expected:
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="WhatsApp webhook verification failed.")


def _process_whatsapp_payload(payload: dict[str, Any]) -> None:
    from modules.multi_publisher import MultiPlatformEngine

    engine = MultiPlatformEngine(settings=_live_settings())
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value") or {}
            contacts = {c.get("wa_id"): (c.get("profile") or {}).get("name", "") for c in value.get("contacts", [])}
            for msg in value.get("messages", []):
                if msg.get("type") != "text":
                    continue
                from_phone = str(msg.get("from", ""))
                msg_id = str(msg.get("id", ""))
                text_body = (msg.get("text") or {}).get("body", "")
                sender_name = contacts.get(from_phone, "")
                try:
                    engine.handle_incoming_whatsapp_message(from_phone, sender_name, text_body, msg_id)
                except Exception as exc:
                    logger.exception("WhatsApp message handler failed: %s", exc)


@app.post("/webhook/whatsapp")
async def receive_whatsapp_webhook(request: Request, background_tasks: BackgroundTasks) -> dict[str, str]:
    """Receive live WhatsApp Business messages and process AI auto-reply + lead capture in background."""
    from api.fb_webhook import _verify_meta_signature

    _verify_meta_signature(await request.body(), request.headers.get("X-Hub-Signature-256"), _live_settings())
    payload = await request.json()
    background_tasks.add_task(_process_whatsapp_payload, payload)
    return {"status": "received"}


# ==============================================================================
# Weekly Finance Ledger & Executive Analytics PDF / Telegram Report
# ==============================================================================
@app.get("/reports/ledger")
def api_list_ledger(days: int = Query(7, ge=1, le=3650)) -> dict[str, Any]:
    from modules.weekly_report import WeeklyReportEngine

    eng = WeeklyReportEngine(settings=_live_settings())
    return {"entries": eng.list_entries(limit=100), "metrics": eng.get_period_metrics(days=days)}


@app.post("/reports/ledger")
def api_add_ledger(req: LedgerEntryRequest) -> dict[str, Any]:
    from modules.weekly_report import WeeklyReportEngine

    try:
        saved = WeeklyReportEngine(settings=_live_settings()).add_entry(
            entry_type=req.entry_type,
            category=req.category,
            amount=req.amount,
            note=req.note,
            entry_date=req.entry_date,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "saved", "entry": saved}


@app.delete("/reports/ledger/{entry_id}")
def api_delete_ledger(entry_id: int, x_owner_pin: str = Header("")) -> dict[str, Any]:
    confirm_sensitive(x_owner_pin)
    from modules.weekly_report import WeeklyReportEngine

    WeeklyReportEngine(settings=_live_settings()).delete_entry(entry_id)
    return {"status": "deleted", "id": entry_id}


@app.post("/reports/weekly/generate")
def api_generate_weekly_report(req: WeeklyReportRequest, x_owner_pin: str = Header("")) -> dict[str, Any]:
    if req.send_telegram:
        confirm_sensitive(x_owner_pin)
    from modules.weekly_report import WeeklyReportEngine

    return WeeklyReportEngine(settings=_live_settings()).generate_weekly_report(
        days=req.days,
        voice_override=req.voice,
        send_telegram=req.send_telegram,
    )


@app.get("/reports/download/{filename}")
def api_download_report(filename: str) -> FileResponse:
    from modules.weekly_report import REPORTS_DIR

    safe = Path(filename).name
    if safe != filename or not safe.lower().endswith((".pdf", ".mp3", ".ics")):
        raise HTTPException(status_code=400, detail="Invalid report filename.")
    target = REPORTS_DIR / safe
    if not target.exists():
        raise HTTPException(status_code=404, detail="Report file not found.")
    media = "application/pdf" if safe.lower().endswith(".pdf") else ("text/calendar" if safe.lower().endswith(".ics") else "audio/mpeg")
    return FileResponse(path=str(target), media_type=media, filename=safe)


@app.get("/bookings")
def api_list_bookings(limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
    from modules.executive_automation import ExecutiveAutomationEngine

    return {"bookings": ExecutiveAutomationEngine(_live_settings()).list_client_bookings(limit=limit, status="")}


@app.get("/integrations/status")
def api_integrations_status(live: bool = False) -> dict[str, Any]:
    from modules.executive_automation import ExecutiveAutomationEngine

    return ExecutiveAutomationEngine(_live_settings()).check_connected_platforms(live=live)


class KnowledgeDocRequest(BaseModel):
    title: NonEmpty = Field(max_length=160)
    content: NonEmpty = Field(max_length=25000)
    category: str = Field(default="business", max_length=40)


@app.get("/knowledge")
def api_list_knowledge(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    from modules.knowledge_rag import BusinessKnowledgeRAG

    return {"documents": BusinessKnowledgeRAG(_live_settings()).list_documents(limit=limit)}


@app.post("/knowledge")
def api_add_knowledge(req: KnowledgeDocRequest) -> dict[str, Any]:
    from modules.knowledge_rag import BusinessKnowledgeRAG

    doc = BusinessKnowledgeRAG(_live_settings()).add_document(
        title=req.title, content=req.content, category=req.category, source="api"
    )
    return {"status": "indexed", "document": doc}


@app.delete("/knowledge/{doc_id}")
def api_delete_knowledge(doc_id: int, x_owner_pin: str = Header("")) -> dict[str, Any]:
    confirm_sensitive(x_owner_pin)
    from modules.knowledge_rag import BusinessKnowledgeRAG

    BusinessKnowledgeRAG(_live_settings()).delete_document(doc_id)
    return {"status": "deleted", "id": doc_id}


@app.get("/knowledge/search")
def api_search_knowledge(q: str = Query(..., min_length=1), top_k: int = Query(default=5, ge=1, le=15)) -> dict[str, Any]:
    from modules.knowledge_rag import BusinessKnowledgeRAG

    return {"query": q, "matches": BusinessKnowledgeRAG(_live_settings()).search(query=q, top_k=top_k)}


@app.get("/voice/alerts")
def api_list_alerts(include_ack: bool = False) -> dict[str, Any]:
    from modules.proactive_engine import ProactiveEngine

    return {"alerts": ProactiveEngine(_live_settings()).list_alerts(include_acknowledged=include_ack)}


@app.post("/voice/alerts/{alert_id}/ack")
def api_ack_alert(alert_id: int) -> dict[str, Any]:
    from modules.proactive_engine import ProactiveEngine

    ProactiveEngine(_live_settings()).acknowledge_alert(alert_id)
    return {"status": "acknowledged", "id": alert_id}


@app.post("/voice/alerts/scan")
def api_scan_alerts(force_briefing: bool = False) -> dict[str, Any]:
    from modules.proactive_engine import ProactiveEngine

    return ProactiveEngine(_live_settings()).run_cycle(force_briefing=force_briefing)


@app.get("/youtube/resolve")
def api_youtube_resolve(q: str = Query(..., min_length=2, max_length=250)) -> dict[str, Any]:
    from modules.youtube_connect import resolve_youtube_channel

    cfg = _live_settings()
    try:
        return resolve_youtube_channel(q, api_key=cfg.youtube_api_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/youtube/status")
def api_youtube_status(live: bool = False) -> dict[str, Any]:
    from modules.youtube_connect import inspect_youtube_connection, list_youtube_channels

    cfg = _live_settings()
    return {
        "connection": inspect_youtube_connection(cfg, live_check=live),
        "channels": list_youtube_channels(cfg),
    }


@app.get("/auth/youtube/start")
def api_youtube_oauth_start(
    request: Request,
    label: str = Query(default="", max_length=80),
    make_default: bool = Query(default=True),
) -> dict[str, str]:
    from modules.youtube_connect import build_web_oauth_url

    cfg = _live_settings()
    redirect_uri = str(request.url_for("api_youtube_oauth_callback"))
    try:
        return build_web_oauth_url(cfg, redirect_uri=redirect_uri, label=label, make_default=make_default)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/auth/youtube/callback", response_class=HTMLResponse)
def api_youtube_oauth_callback(
    state: str = Query(default=""),
    code: str = Query(default=""),
    error: str = Query(default=""),
) -> HTMLResponse:
    import html as html_lib
    from modules.youtube_connect import complete_web_oauth

    dash_port = os.getenv("DASHBOARD_PORT", os.getenv("PORT", "8501"))
    dash_url = "/" if _live_settings().public_base_url else f"http://127.0.0.1:{dash_port}"
    if error:
        safe_err = html_lib.escape(error)
        return HTMLResponse(
            f"<!doctype html><html lang='bn'><meta charset='utf-8'><title>YouTube Connect Cancelled</title>"
            f"<body style='background:#080B12;color:#F8FAFC;font-family:system-ui;display:grid;place-items:center;min-height:100vh;margin:0'>"
            f"<div style='max-width:420px;padding:28px;border-radius:20px;background:#111726;border:1px solid rgba(244,63,94,.4);text-align:center'>"
            f"<h2 style='color:#FDA4AF;margin-top:0'>YouTube OAuth Cancelled</h2><p>{safe_err}</p>"
            f"<a href='{dash_url}' style='display:inline-block;margin-top:12px;padding:10px 18px;border-radius:12px;background:#4F46E5;color:#fff;text-decoration:none'>ড্যাশবোর্ডে ফিরে যান</a>"
            f"</div></body></html>",
            status_code=400,
        )
    try:
        res = complete_web_oauth(state=state, code=code, settings=_live_settings())
        ch = res.get("channel") or {}
        title = html_lib.escape(ch.get("title") or res.get("label") or "YouTube Channel")
        cid = html_lib.escape(ch.get("channel_id") or "")
        return HTMLResponse(
            f"<!doctype html><html lang='bn'><meta charset='utf-8'><title>YouTube Connected!</title>"
            f"<body style='background:#080B12;color:#F8FAFC;font-family:system-ui;display:grid;place-items:center;min-height:100vh;margin:0'>"
            f"<div style='max-width:440px;padding:28px;border-radius:20px;background:#111726;border:1px solid rgba(16,185,129,.45);text-align:center'>"
            f"<h2 style='color:#6EE7B7;margin-top:0'>YouTube Channel Connected</h2>"
            f"<p style='font-size:1.05rem;font-weight:600'>{title}</p>"
            f"<p style='color:#94A3B8;font-family:monospace;font-size:.86rem'>{cid}</p>"
            f"<p style='color:#CBD5E1;font-size:.9rem'>চ্যানেল যাচাই হয়েছে। Upload, Analytics ও Comment Replies-এর অনুমতি Settings থেকে দেখুন।</p>"
            f"<a href='{dash_url}' style='display:inline-block;margin-top:14px;padding:11px 22px;border-radius:12px;background:linear-gradient(135deg,#059669,#0EA5E9);color:#fff;font-weight:600;text-decoration:none'>ড্যাশবোর্ডে ফিরে যান</a>"
            f"</div></body></html>"
        )
    except Exception:
        safe_err = "অনুমোদন সম্পন্ন হয়নি। ড্যাশবোর্ড থেকে আবার YouTube Connect শুরু করুন।"
        return HTMLResponse(
            f"<!doctype html><html lang='bn'><meta charset='utf-8'><title>YouTube OAuth Error</title>"
            f"<body style='background:#080B12;color:#F8FAFC;font-family:system-ui;display:grid;place-items:center;min-height:100vh;margin:0'>"
            f"<div style='max-width:440px;padding:28px;border-radius:20px;background:#111726;border:1px solid rgba(244,63,94,.4);text-align:center'>"
            f"<h2 style='color:#FDA4AF;margin-top:0'>YouTube Connect Failed</h2><p style='color:#CBD5E1'>{safe_err}</p>"
            f"<a href='{dash_url}' style='display:inline-block;margin-top:12px;padding:10px 18px;border-radius:12px;background:#4F46E5;color:#fff;text-decoration:none'>ড্যাশবোর্ডে ফিরে যান</a>"
            f"</div></body></html>",
            status_code=400,
        )


# ==============================================================================
# Mobile PWA App Support (/manifest.webmanifest, /sw.js, /pwa/*.png)
# ==============================================================================
@app.get("/manifest.webmanifest")
def pwa_manifest() -> Any:
    from fastapi.responses import JSONResponse

    manifest = {
        "name": "Edge Assistant Pro",
        "short_name": "Edge AI",
        "description": "Hands-Free Bangladeshi Bangla AI Executive Partner & Video Growth Studio",
        "start_url": "/live",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait-primary",
        "background_color": "#0E1117",
        "theme_color": "#0E1117",
        "icons": [
            {"src": "/pwa/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/pwa/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }
    return JSONResponse(content=manifest, media_type="application/manifest+json")


@app.get("/sw.js")
def pwa_service_worker() -> PlainTextResponse:
    sw_code = """
const CACHE_NAME = 'edge-assistant-pwa-v3';
const SHELL_URLS = ['/manifest.webmanifest', '/pwa/icon-192.png', '/pwa/icon-512.png'];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((c) => c.addAll(SHELL_URLS)).catch(() => {}));
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k.startsWith('edge-assistant-pwa-') && k !== CACHE_NAME).map((k) => caches.delete(k))))
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  // Cache the application shell only, never personal data or rendered videos.
  if (event.request.method !== 'GET' || url.origin !== self.location.origin ||
      url.search || !SHELL_URLS.includes(url.pathname)) {
    return;
  }
  event.respondWith(
    fetch(event.request)
      .then((resp) => {
        if (resp && resp.status === 200 && url.origin === self.location.origin) {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then((c) => c.put(event.request, clone)).catch(() => {});
        }
        return resp;
      })
      .catch(() => caches.match(event.request))
  );
});
""".strip()
    return PlainTextResponse(
        content=sw_code,
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


@app.get("/pwa/{icon_name}")
def pwa_icon(icon_name: str) -> FileResponse:
    from modules.pwa_assets import ensure_pwa_icons

    icons = ensure_pwa_icons()
    target = icons.get(Path(icon_name).name)
    if not target or not target.exists():
        raise HTTPException(status_code=404, detail="PWA icon not found.")
    return FileResponse(path=str(target), media_type="image/png")


@app.post("/voice/chat_vision")
async def voice_chat_vision(
    image: UploadFile = File(..., description="Photo Studio shot, thumbnail, or business document image."),
    question: str = Form(default=""),
    session_id: str = Form(default="live"),
    voice: str = Form(default="bn-BD-NabanitaNeural"),
    rate: str = Form(default="+4%"),
) -> dict[str, Any]:
    """Multimodal Vision: analyze uploaded photo/thumbnail/document and reply in spoken Bangladeshi Bangla."""
    img_bytes = await image.read()
    if not img_bytes:
        raise HTTPException(status_code=400, detail="Uploaded image is empty.")

    mime_type = image.content_type or "image/jpeg"
    history = _SESSION_HISTORY.get(session_id, [])
    try:
        agent = _get_agent()
        result = await run_in_threadpool(
            agent.analyze_image_and_speak,
            image_bytes=img_bytes,
            mime_type=mime_type,
            question=question,
            history=history,
            voice_override=voice,
            rate=rate,
        )
    except Exception as exc:
        logger.exception("Vision analysis failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    history.append(history_item(result.transcript,result.reply_text,result.actions_triggered))
    _SESSION_HISTORY[session_id] = history[-10:]

    audio_b64 = ""
    if result.audio_path and result.audio_path.exists():
        audio_b64 = base64.b64encode(result.audio_path.read_bytes()).decode("utf-8")

    return {
        "transcript": result.transcript,
        "reply_text": result.reply_text,
        "actions_triggered": result.actions_triggered,
        "audio_base64": audio_b64,
        "latency_ms": result.latency_ms,
    }


@app.get("/voice/health")
def voice_health() -> dict[str, Any]:
    return {"status": "ok", "speaker_guard": 1, "smart_voice": 1, "personal_voice": 2}


@app.post("/voice/chat")
async def voice_chat(
    audio: UploadFile = File(..., description="Recorded Bengali/Banglish audio (.wav, .webm, .mp3, .ogg)."),
    session_id: str = Form(default="default"),
    voice: str = Form(default="bn-BD-NabanitaNeural"),
    rate: str = Form(default="+8%"),
    owner_pin: str = Form(default=""),
    proof: UploadFile | None = File(default=None),
    recognition: str = Form(default="auto"),
    clean_noise: bool = Form(default=False),
) -> dict[str, Any]:
    """Transcribe audio, execute tools, synthesize studio Bangla reply, and return JSON + latency_ms."""
    audio_bytes = await _check_speaker(audio, owner_pin, proof)
    mime_type = audio.content_type or "audio/wav"
    voice_input = await _voice_input(audio_bytes,mime_type,recognition,clean_noise)
    history = _SESSION_HISTORY.get(session_id, [])

    try:
        agent = _get_agent()
        result = await run_in_threadpool(
            agent.respond_to_text if "transcript" in voice_input else agent.process_audio,
            **voice_input,
            history=history,
            voice_override=voice,
            rate=rate,
        )
    except Exception as exc:
        logger.exception("Voice chat processing failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    history.append(history_item(result.transcript,result.reply_text,result.actions_triggered))
    _SESSION_HISTORY[session_id] = history[-10:]

    audio_url: str | None = None
    audio_base64: str | None = None
    if result.audio_path and result.audio_path.exists():
        audio_url = f"/voice/audio/{result.audio_path.name}"
        audio_base64 = base64.b64encode(result.audio_path.read_bytes()).decode("utf-8")

    return {
        "session_id": session_id,
        "transcript": result.transcript,
        "reply_text": result.reply_text,
        "actions_triggered": result.actions_triggered,
        "audio_url": audio_url,
        "audio_base64": audio_base64,
        "audio_mime": result.audio_mime,
        "latency_ms": result.latency_ms,
    }


@app.get("/voice/audio/{filename}")
def serve_voice_audio(filename: str) -> FileResponse:
    """Serve generated Bangla TTS MP3 files and auto-clean files older than 1 hour."""
    cleanup_old_audio(VOICE_CACHE_DIR, max_age_seconds=3600)

    safe_name = Path(filename).name
    if safe_name != filename or not safe_name.endswith(".mp3"):
        raise HTTPException(status_code=400, detail="Invalid audio filename.")

    target = VOICE_CACHE_DIR / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="Audio file not found or expired.")

    return FileResponse(path=str(target), media_type="audio/mpeg", filename=safe_name)


@app.get("/live", response_class=HTMLResponse)
def live_voice_page() -> HTMLResponse:
    """Serve full-screen top-level Edge Assistant Live Voice UI (no iframe microphone restrictions)."""
    from ui.voice_tab import LIVE_VOICE_WIDGET_HTML

    html = LIVE_VOICE_WIDGET_HTML.replace("__API_BASE__", "").replace("__EDGE_TOKEN__", "")
    standalone_css = (
        "<style>"
        "html,body{min-height:100vh;margin:0;padding:0;}"
        "</style></head>"
    )
    html = html.replace("</head>", standalone_css, 1)
    return HTMLResponse(content=html)


@app.websocket("/voice/live/ws")
async def voice_live_ws(websocket: WebSocket, voice: str = "Fola") -> None:
    """Real-time Gemini Live 1 (v1beta) bidirectional Bangla voice call WebSocket."""
    from modules.gemini_live import run_live_websocket

    await run_live_websocket(websocket=websocket, settings=_live_settings(), voice=voice)
