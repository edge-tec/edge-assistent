from fastapi import APIRouter, HTTPException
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
def change_context(data: Preference):
    from api.voice_api import _SESSION_HISTORY
    state = AssistantState(live_settings().db_path)
    result = state.configure(data.remember,data.clear)
    if data.clear:
        _SESSION_HISTORY.clear()
    return result


@router.get("/approvals")
def approvals():
    return {"items":AssistantState(live_settings().db_path).pending()}


@router.post("/approvals/{key}")
def decide(key: str, data: Decision):
    cfg = live_settings()
    try:
        return AssistantState(cfg.db_path).decide(key,data.approve,cfg)
    except ValueError as exc:
        raise HTTPException(409,detail=str(exc)) from exc
