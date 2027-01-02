"""FastAPI router for the Persistent Task Engine, Multi-API Failover Health & Self-Healing Controls."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from config.settings import live_settings
from modules.provider_failover import ProviderFailoverManager
from modules.task_engine import PersistentTaskEngine

router = APIRouter()


class TaskSubmitRequest(BaseModel):
    task_type: str = "video_production"
    instructions: str
    queue_name: str = ""
    priority: int = Field(default=50, ge=1, le=100)
    config: dict[str, Any] = Field(default_factory=dict)
    dependencies: list[str] = Field(default_factory=list)
    idempotency_key: str = ""


class TaskControlRequest(BaseModel):
    action: str  # start | pause | resume | retry | cancel | priority
    priority: int | None = Field(default=None, ge=1, le=100)


class EmergencyStopRequest(BaseModel):
    active: bool
    reason: str = ""


def _default_queue_for(task_type: str) -> str:
    t = (task_type or "").lower()
    if "video" in t or "render" in t:
        return "rendering"
    if "publish" in t or "upload" in t:
        return "publishing"
    if "research" in t or "trend" in t or "competitor" in t:
        return "research"
    if "ai" in t or "script" in t or "chat" in t:
        return "ai_generation"
    return "general"


@router.get("/tasks/dashboard")
def api_tasks_dashboard() -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    return {**eng.dashboard_summary(), "tasks": eng.list_tasks(limit=100)}


@router.get("/tasks")
def api_list_tasks(status: str = "", queue_name: str = "", limit: int = 100) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    return {"tasks": eng.list_tasks(status=status, queue_name=queue_name, limit=limit)}


@router.post("/tasks/submit")
def api_submit_task(req: TaskSubmitRequest) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    qname = req.queue_name.strip() or _default_queue_for(req.task_type)
    task = eng.create_task(
        task_type=req.task_type,
        instructions=req.instructions,
        queue_name=qname,
        config=req.config,
        priority=req.priority,
        dependencies=req.dependencies,
        idempotency_key=req.idempotency_key,
    )
    return {"ok": True, "task": task}


@router.post("/tasks/{task_id}/control")
def api_control_task(task_id: str, req: TaskControlRequest) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    try:
        updated = eng.control_task(task_id, req.action, priority=req.priority)
        return {"ok": True, "task": updated}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@router.get("/tasks/{task_id}/logs")
def api_task_logs(task_id: str, limit: int = 80) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    return {"task_id": task_id, "logs": eng.get_logs(task_id, limit=limit)}


@router.get("/tasks/{task_id}/checkpoints")
def api_task_checkpoints(task_id: str) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    return {"task_id": task_id, "checkpoints": eng.get_checkpoints(task_id)}


@router.post("/tasks/emergency_stop")
def api_emergency_stop(req: EmergencyStopRequest) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    return {"ok": True, "emergency_stop": eng.set_emergency_stop(req.active, req.reason)}


@router.get("/providers/health")
def api_providers_health() -> dict[str, Any]:
    return ProviderFailoverManager(live_settings()).get_dashboard_snapshot()


@router.post("/providers/{provider_id}/reset")
def api_reset_provider(provider_id: str) -> dict[str, Any]:
    mgr = ProviderFailoverManager(live_settings())
    mgr.reset_provider(provider_id)
    return {"ok": True, "provider_id": provider_id}
