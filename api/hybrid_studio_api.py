"""REST API Endpoints for the Human-Like AI Voice Engine, Whisper Dual-Language Subtitle Studio & HyperFrames + FFmpeg Hybrid Render Engine."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from config.settings import live_settings
from modules.hybrid_video_engine import (
    RENDER_PROFILES,
    HybridVideoEngine,
    detect_ffmpeg_encoders,
    detect_hyperframes_cli,
)
from modules.subtitle_engine import WhisperSubtitleEngine
from modules.voice_engine import (
    NARRATION_STYLE_PRESETS,
    VOICE_MODES,
    HumanVoiceEngine,
    PronunciationDictionary,
    VoiceStageBlockedError,
)

router = APIRouter(tags=["Hybrid Voice & Video Studio"])


class VoicePreviewRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=3000)
    locale: str = Field(default="bn-BD")
    style: str = Field(default="documentary")
    mode: str = Field(default="auto_smart")
    provider: str = Field(default="")
    voice_name: str = Field(default="")


class PronunciationEntryRequest(BaseModel):
    term: str = Field(..., min_length=1, max_length=120)
    spoken: str = Field(..., min_length=1, max_length=240)
    locale: str = Field(default="bn-BD")


class SubtitleCueUpdateRequest(BaseModel):
    project_dir: str = Field(..., min_length=1)
    language: str = Field(default="bn")
    cue_index: int = Field(..., ge=1)
    new_text: str = Field(..., min_length=1)
    new_start: float | None = None
    new_end: float | None = None
    aspect: str = Field(default="16:9")


class HybridRenderRequest(BaseModel):
    channel_name: str = Field(default="EdgeStudio")
    project_id: str = Field(default="")
    title: str = Field(..., min_length=2, max_length=200)
    scenes: list[dict[str, Any]] = Field(..., min_length=1)
    locale: str = Field(default="bn-BD")
    style: str = Field(default="documentary")
    voice_mode: str = Field(default="auto_smart")
    preferred_voice_provider: str = Field(default="")
    voice_name: str = Field(default="")
    profiles: list[str] = Field(default_factory=lambda: ["1080p_youtube"])
    burn_subtitles: bool = Field(default=True)
    use_hyperframes_cli_render: bool = Field(default=False)


class PartialSceneRerenderRequest(BaseModel):
    project_dir: str = Field(..., min_length=1)
    scene_id: str = Field(..., min_length=1)
    updated_scene: dict[str, Any]
    profile_id: str = Field(default="1080p_youtube")


@router.get("/studio/voice/audit")
def api_voice_audit() -> dict[str, Any]:
    eng = HumanVoiceEngine(live_settings())
    return eng.audit_existing_voice_system()


@router.get("/studio/voice/providers")
def api_voice_providers(locale: str = "bn-BD") -> dict[str, Any]:
    eng = HumanVoiceEngine(live_settings())
    return {
        "locale": locale,
        "modes": list(VOICE_MODES.keys()),
        "styles": list(NARRATION_STYLE_PRESETS.keys()),
        "providers": eng.list_providers(locale=locale),
    }


@router.post("/studio/voice/preview")
def api_voice_preview(body: VoicePreviewRequest) -> dict[str, Any]:
    cfg = live_settings()
    eng = HumanVoiceEngine(cfg)
    preview_dir = Path(cfg.output_dir) / "voice_previews"
    preview_dir.mkdir(parents=True, exist_ok=True)
    stem = preview_dir / f"preview_{int(time.time())}"
    try:
        return eng.synthesize_segment(
            body.text,
            stem,
            locale=body.locale,
            style=body.style,
            mode=body.mode,
            preferred_provider=body.provider,
            voice_name=body.voice_name,
            master=True,
        )
    except VoiceStageBlockedError as exc:
        raise HTTPException(status_code=503, detail={"error": exc.reason, "report": exc.report}) from exc


@router.get("/studio/voice/dictionary")
def api_list_pronunciation_dict(locale: str = "") -> dict[str, Any]:
    pd = PronunciationDictionary()
    return {"entries": pd.get_all(locale or None)}


@router.post("/studio/voice/dictionary")
def api_upsert_pronunciation_dict(body: PronunciationEntryRequest) -> dict[str, Any]:
    pd = PronunciationDictionary()
    updated = pd.set_entry(body.term, body.spoken, locale=body.locale)
    return {"ok": True, "locale": body.locale, "entries": updated}


@router.delete("/studio/voice/dictionary")
def api_delete_pronunciation_dict(term: str, locale: str = "bn-BD") -> dict[str, Any]:
    pd = PronunciationDictionary()
    removed = pd.delete_entry(term, locale=locale)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Term '{term}' not found.")
    return {"ok": True, "deleted": term, "locale": locale}


@router.get("/studio/subtitles/backends")
def api_subtitle_backends() -> dict[str, Any]:
    sub = WhisperSubtitleEngine(live_settings())
    return {"backends": sub.available_backends()}


@router.post("/studio/subtitles/update_cue")
def api_update_subtitle_cue(body: SubtitleCueUpdateRequest) -> dict[str, Any]:
    sub = WhisperSubtitleEngine(live_settings())
    try:
        return sub.update_subtitle_cue(
            Path(body.project_dir),
            language=body.language,
            cue_index=body.cue_index,
            new_text=body.new_text,
            new_start=body.new_start,
            new_end=body.new_end,
            aspect=body.aspect,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/studio/hybrid/capabilities")
def api_hybrid_capabilities() -> dict[str, Any]:
    cfg = live_settings()
    return {
        "hyperframes": detect_hyperframes_cli(),
        "ffmpeg": detect_ffmpeg_encoders(cfg.ffmpeg_hwaccel),
        "render_profiles": {k: v.to_dict() for k, v in RENDER_PROFILES.items()},
        "voice_modes": list(VOICE_MODES.keys()),
        "narration_styles": list(NARRATION_STYLE_PRESETS.keys()),
    }


@router.post("/studio/hybrid/produce")
def api_hybrid_produce(body: HybridRenderRequest) -> dict[str, Any]:
    cfg = live_settings()
    eng = HybridVideoEngine(cfg)
    pid = body.project_id.strip() or f"hybrid_{int(time.time())}"
    try:
        return eng.produce_hybrid_video(
            channel_name=body.channel_name,
            project_id=pid,
            title=body.title,
            scenes=body.scenes,
            locale=body.locale,
            style=body.style,
            voice_mode=body.voice_mode,
            preferred_voice_provider=body.preferred_voice_provider,
            voice_name=body.voice_name,
            profiles=body.profiles,
            burn_subtitles=body.burn_subtitles,
            use_hyperframes_cli_render=body.use_hyperframes_cli_render,
        )
    except VoiceStageBlockedError as exc:
        raise HTTPException(status_code=503, detail={"status": "BLOCKED", "reason": exc.reason, "report": exc.report}) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/studio/hybrid/rerender_scene")
def api_hybrid_rerender_scene(body: PartialSceneRerenderRequest) -> dict[str, Any]:
    eng = HybridVideoEngine(live_settings())
    try:
        return eng.re_render_single_scene(
            project_dir=Path(body.project_dir),
            scene_id=body.scene_id,
            updated_scene=body.updated_scene,
            profile_id=body.profile_id,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/studio/hybrid/projects")
def api_list_hybrid_projects() -> dict[str, Any]:
    eng = HybridVideoEngine(live_settings())
    projects: list[dict[str, Any]] = []
    if eng.videos_channels_root.is_dir():
        for summary_file in sorted(eng.videos_channels_root.glob("*/*/metadata/production_summary.json"), reverse=True)[:50]:
            try:
                data = json.loads(summary_file.read_text(encoding="utf-8"))
                projects.append(
                    {
                        "channel_name": data.get("channel_name", ""),
                        "project_id": data.get("project_id", ""),
                        "title": data.get("title", ""),
                        "locale": data.get("locale", ""),
                        "ok": data.get("ok", False),
                        "project_dir": data.get("project_dir", str(summary_file.parents[1])),
                        "completed_at": data.get("completed_at", ""),
                    }
                )
            except (OSError, ValueError):
                continue
    return {"projects": projects}


# ---------------------------------------------------------------------------
# Voice Character Studio, Custom Duration, Channel Niche Lock, Schedules & FB Manual Approval
# ---------------------------------------------------------------------------

class DefaultVoiceCharacterRequest(BaseModel):
    scope_key: str = Field(default="global")
    mode: str = Field(default="manual")
    character_id: str = Field(default="professional_male")
    provider: str = Field(default="")
    voice_id: str = Field(default="")
    locale: str = Field(default="bn-BD")
    speed: float = Field(default=1.0)
    stability: float = Field(default=0.6)
    style: str = Field(default="documentary")


class ChannelNicheLockRequest(BaseModel):
    channel_id: str = Field(..., min_length=1)
    channel_name: str = Field(..., min_length=1)
    primary_niche: str = Field(..., min_length=2)
    approved_sub_niches: list[str] = Field(default_factory=list)
    target_audience: str = Field(default="")
    target_country: str = Field(default="BD")
    default_language: str = Field(default="bn-BD")
    default_voice_character: str = Field(default="professional_male")
    default_video_type: str = Field(default="long_form_youtube")
    default_duration_sec: int = Field(default=300, ge=10, le=7200)
    owner_authorized_niche_change: bool = Field(default=False)


class ChannelScheduleRequest(BaseModel):
    channel_id: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    publish_time_hhmm: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    recurrence: str = Field(default="daily")
    timezone_name: str = Field(default="Asia/Dhaka")
    duration_sec: int = Field(default=300, ge=10, le=7200)
    video_type: str = Field(default="long_form_youtube")
    language: str = Field(default="bn-BD")
    voice_character: str = Field(default="professional_male")
    auto_publish_youtube: bool = Field(default=True)


@router.get("/studio/voice/characters")
def api_list_voice_characters() -> dict[str, Any]:
    from modules.video_production_core import VOICE_CHARACTER_CATALOG, ChannelNicheLockManager
    mgr = ChannelNicheLockManager(live_settings())
    return {
        "characters": VOICE_CHARACTER_CATALOG,
        "default_character": mgr.get_default_voice_character("global"),
    }


@router.post("/studio/voice/default_character")
def api_save_default_voice_character(body: DefaultVoiceCharacterRequest) -> dict[str, Any]:
    from modules.video_production_core import ChannelNicheLockManager
    mgr = ChannelNicheLockManager(live_settings())
    try:
        saved = mgr.save_default_voice_character(**body.model_dump())
        return {"ok": True, "default_character": saved}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/studio/duration/plan")
def api_plan_video_duration(duration: str = "5m", locale: str = "bn-BD", video_type: str = "long_form_youtube") -> dict[str, Any]:
    from modules.video_production_core import DURATION_PRESETS_SEC, plan_video_duration
    try:
        plan = plan_video_duration(duration, locale=locale, video_type=video_type)
        return {"presets": DURATION_PRESETS_SEC, "plan": plan.to_dict()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/studio/video/types")
def api_video_production_types() -> dict[str, Any]:
    from modules.video_production_core import VIDEO_PRODUCTION_TYPES
    return {"video_types": VIDEO_PRODUCTION_TYPES}


@router.get("/studio/channels/niche_lock")
def api_list_channel_niche_locks() -> dict[str, Any]:
    from modules.video_production_core import ChannelNicheLockManager
    return {"channels": ChannelNicheLockManager(live_settings()).list_channels()}


@router.post("/studio/channels/niche_lock")
def api_save_channel_niche_lock(body: ChannelNicheLockRequest) -> dict[str, Any]:
    from modules.video_production_core import ChannelNicheLockManager
    try:
        saved = ChannelNicheLockManager(live_settings()).save_channel_config(**body.model_dump())
        return {"ok": True, "channel": saved}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/studio/channels/schedules")
def api_list_channel_schedules(channel_id: str = "") -> dict[str, Any]:
    from modules.video_production_core import ChannelPublishingScheduler
    sched = ChannelPublishingScheduler(live_settings())
    items = sched.list_schedules(channel_id=channel_id)
    for it in items:
        it["next_window"] = sched.next_production_window(it)
    return {"schedules": items}


@router.post("/studio/channels/schedules")
def api_create_channel_schedule(body: ChannelScheduleRequest) -> dict[str, Any]:
    from modules.video_production_core import ChannelPublishingScheduler
    try:
        saved = ChannelPublishingScheduler(live_settings()).create_schedule(**body.model_dump())
        return {"ok": True, "schedule": saved}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/studio/facebook/approvals")
def api_list_fb_video_approvals(status: str = "") -> dict[str, Any]:
    from modules.fb_approval_gateway import FacebookManualApprovalGateway
    return {"approvals": FacebookManualApprovalGateway(live_settings()).list_queue(status=status)}


@router.post("/studio/facebook/approvals/{approval_id}/approve")
def api_approve_fb_video(approval_id: str) -> dict[str, Any]:
    from modules.fb_approval_gateway import FacebookManualApprovalGateway
    try:
        rec = FacebookManualApprovalGateway(live_settings()).approve(approval_id, approved_by="owner")
        return {"ok": True, "approval": rec}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/studio/facebook/approvals/{approval_id}/reject")
def api_reject_fb_video(approval_id: str, reason: str = "Owner declined") -> dict[str, Any]:
    from modules.fb_approval_gateway import FacebookManualApprovalGateway
    try:
        rec = FacebookManualApprovalGateway(live_settings()).reject(approval_id, reason=reason)
        return {"ok": True, "approval": rec}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
