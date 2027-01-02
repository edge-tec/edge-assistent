"""FastAPI router for Persistent Task Management, Real-Time SSE Streaming, Schedules, Storage Versioning, Smart Project Editing, Backups & Audit Logs."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from config.settings import live_settings
from modules.provider_failover import ProviderFailoverManager
from modules.storage_manager import PermanentStorageManager
from modules.task_engine import PersistentTaskEngine
from modules.task_scheduler import PersistentTaskScheduler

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


class TaskEditRequest(BaseModel):
    task_name: str | None = None
    task_description: str | None = None
    instructions: str | None = None
    priority: int | None = Field(default=None, ge=1, le=100)
    assigned_agent: str | None = None
    assigned_model: str | None = None
    scheduled_for: str | None = None
    output_dir: str | None = None
    config: dict[str, Any] | None = None


class ScheduleCreateRequest(BaseModel):
    name: str
    schedule_type: str = "daily"  # once | daily | weekly | monthly | interval | cron
    schedule_spec: str = "09:00"
    task_type: str = "video_production"
    instructions: str
    queue_name: str = ""
    priority: int = Field(default=55, ge=1, le=100)
    missed_policy: str = "run_once"
    config: dict[str, Any] = Field(default_factory=dict)


class ProjectEditRequest(BaseModel):
    project_dir: str
    project_id: str = ""
    updates: dict[str, Any] = Field(default_factory=dict)


class RestoreVersionRequest(BaseModel):
    file_path: str
    version_id: int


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


@router.get("/tasks/stream")
async def api_tasks_sse_stream() -> StreamingResponse:
    """Real-time Server-Sent Events (SSE) stream pushing live task states, progress & hardware metrics."""
    async def _gen():
        for _ in range(300):  # 5-minute window, auto-reconnects cleanly via EventSource
            try:
                eng = PersistentTaskEngine(live_settings())
                snap = {**eng.dashboard_summary(), "tasks": eng.list_tasks(limit=50)}
                yield f"data: {json.dumps(snap, ensure_ascii=False, default=str)}\n\n"
            except Exception as exc:
                yield f"data: {json.dumps({'error': str(exc)[:160]})}\n\n"
            await asyncio.sleep(2.0)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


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
    eng.record_audit("task_created", source="api", task_id=task["task_id"], details=req.instructions[:160])
    return {"ok": True, "task": task}


@router.put("/tasks/{task_id}")
def api_edit_task(task_id: str, req: TaskEditRequest) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    try:
        return {"ok": True, **eng.edit_task(task_id, updates, source="api")}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@router.post("/tasks/{task_id}/control")
def api_control_task(task_id: str, req: TaskControlRequest) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    try:
        updated = eng.control_task(task_id, req.action, priority=req.priority)
        eng.record_audit(f"task_{req.action}", source="api", task_id=task_id)
        return {"ok": True, "task": updated}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@router.post("/tasks/{task_id}/duplicate")
def api_duplicate_task(task_id: str) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    try:
        return {"ok": True, "task": eng.duplicate_task(task_id)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@router.post("/tasks/{task_id}/archive")
def api_archive_task(task_id: str) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    return {"ok": True, "task": eng.archive_task(task_id)}


@router.get("/tasks/{task_id}/export")
def api_export_task(task_id: str) -> dict[str, Any]:
    eng = PersistentTaskEngine(live_settings())
    try:
        return eng.export_task_data(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@router.get("/tasks/{task_id}/subtasks")
def api_task_subtasks(task_id: str) -> dict[str, Any]:
    return PersistentTaskEngine(live_settings()).get_subtask_tree(task_id)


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


@router.get("/schedules")
def api_list_schedules() -> dict[str, Any]:
    return {"schedules": PersistentTaskScheduler(live_settings()).list_schedules()}


@router.post("/schedules")
def api_create_schedule(req: ScheduleCreateRequest) -> dict[str, Any]:
    sched = PersistentTaskScheduler(live_settings())
    try:
        params = req.model_dump()
        params["queue_name"] = req.queue_name.strip() or _default_queue_for(req.task_type)
        row = sched.create_schedule(**params)
    except (ValueError, OverflowError):
        raise HTTPException(422, "Invalid schedule, time or instructions") from None
    return {"ok": True, "schedule": row}


@router.delete("/schedules/{schedule_id}")
def api_delete_schedule(schedule_id: str) -> dict[str, Any]:
    PersistentTaskScheduler(live_settings()).delete_schedule(schedule_id)
    return {"ok": True, "schedule_id": schedule_id}


@router.get("/storage/files")
def api_storage_files(project_id: str = "", task_id: str = "", q: str = "", limit: int = 100) -> dict[str, Any]:
    sm = PermanentStorageManager(live_settings())
    return {"usage": sm.storage_usage_summary(), "files": sm.list_managed_files(project_id=project_id, task_id=task_id, query=q, limit=limit)}


@router.post("/storage/restore")
def api_storage_restore(req: RestoreVersionRequest) -> dict[str, Any]:
    sm = PermanentStorageManager(live_settings())
    try:
        return {"ok": True, "file": sm.restore_version(Path(req.file_path), req.version_id)}
    except (ValueError, FileNotFoundError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/projects/edit")
def api_project_smart_edit(req: ProjectEditRequest) -> dict[str, Any]:
    sm = PermanentStorageManager(live_settings())
    try:
        return sm.edit_youtube_project(Path(req.project_dir), req.updates, project_id=req.project_id)
    except (FileNotFoundError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/backups")
def api_list_backups() -> dict[str, Any]:
    return {"backups": PermanentStorageManager(live_settings()).list_backups()}


@router.post("/backups/create")
def api_create_backup(include_videos: bool = False) -> dict[str, Any]:
    return PermanentStorageManager(live_settings()).create_verified_backup(include_videos=include_videos)


@router.post("/backups/{backup_id}/restore")
def api_restore_backup(backup_id: str) -> dict[str, Any]:
    try:
        return PermanentStorageManager(live_settings()).restore_backup(backup_id)
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/audit/logs")
def api_audit_logs(limit: int = 100, action: str = "") -> dict[str, Any]:
    return {"logs": PersistentTaskEngine(live_settings()).list_audit_logs(limit=limit, action=action)}


@router.get("/providers/health")
def api_providers_health() -> dict[str, Any]:
    return ProviderFailoverManager(live_settings()).get_dashboard_snapshot()


@router.post("/providers/{provider_id}/reset")
def api_reset_provider(provider_id: str) -> dict[str, Any]:
    mgr = ProviderFailoverManager(live_settings())
    mgr.reset_provider(provider_id)
    return {"ok": True, "provider_id": provider_id}


class ComputerPoll(BaseModel):
    device: str = Field(min_length=1,max_length=40)
    job: str = Field(default="",max_length=32)
    status: str = Field(default="",max_length=10)
    result: str = Field(default="",max_length=240)


@router.post("/tasks/desktop-poll")
def desktop_poll(body: ComputerPoll):
    from modules.computer_queue import exchange
    return exchange(PersistentTaskEngine(live_settings()),body.device,body.job,body.status,body.result)
