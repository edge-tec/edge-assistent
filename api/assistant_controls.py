from fastapi import APIRouter, HTTPException, Header, UploadFile
from modules import owner_voice, access
from pydantic import BaseModel, StrictBool
from config.settings import live_settings
from modules.assistant_state import AssistantState

router = APIRouter(prefix="/voice")


class Preference(BaseModel):
    remember: StrictBool
    clear: StrictBool = False


class Decision(BaseModel):
    approve: StrictBool


@router.get("/context")
def context():
    return AssistantState(live_settings().db_path).preferences()


@router.post("/context")
def change_context(data: Preference, x_owner_pin: str = Header("")):
    if data.clear and not access.task_session():
        try:
            owner_voice.require_action(live_settings(),x_owner_pin)
        except owner_voice.OwnerRequired as exc:
            raise HTTPException(403,str(exc)) from None
    from api.voice_api import _SESSION_HISTORY
    state = AssistantState(live_settings().db_path)
    result = state.configure(data.remember,data.clear)
    if data.clear:
        _SESSION_HISTORY.clear()
    return result


@router.get("/approvals")
def approvals():
    cfg = live_settings()
    state = AssistantState(cfg.db_path)
    return {"items":[dict(item,pin_required=state.needs_pin(item["kind"],cfg)) for item in state.pending()]}


@router.post("/approvals/{key}")
def decide(key: str, data: Decision, x_owner_pin: str = Header("")):
    cfg = live_settings()
    try:
        return AssistantState(cfg.db_path).decide(key,data.approve,cfg,x_owner_pin)
    except owner_voice.OwnerRequired as exc:
        raise HTTPException(403,str(exc)) from None
    except ValueError as exc:
        raise HTTPException(409,detail=str(exc)) from exc

@router.post("/guest")
def guest(audio: UploadFile):
    from modules.local_voice import transcribe, guest_answer
    from modules.speaker_encoder import MAX_BYTES
    try:
        return {"reply":guest_answer(transcribe(audio.file.read(MAX_BYTES+1)))}
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(503,str(exc)) from None
