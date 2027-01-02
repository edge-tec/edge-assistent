"""Centralized Persistent Task Execution Engine, Multi-Queue Parallel Worker Pool, Resource Scheduler & Self-Healing Core."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Any, Callable, Iterator

import requests

from config.settings import Settings
from modules.api_quota import BudgetExceeded, BudgetUnavailable
from modules.provider_failover import AllProvidersUnavailableError, ProviderFailoverManager

logger = logging.getLogger("modules.task_engine")

TASK_STATUSES: tuple[str, ...] = (
    # Legacy Title-Case statuses (backward-compatible)
    "Queued",
    "Running",
    "Processing",
    "Rendering",
    "Retrying",
    "Switching API",
    "Recovering",
    "Waiting for Resources",
    "Waiting for Credits",
    "Waiting for Provider",
    "Paused",
    "Validating",
    "Completed",
    "Cancelled",
    # Canonical 15 lifecycle statuses
    "CREATED",
    "PENDING",
    "SCHEDULED",
    "QUEUED",
    "RUNNING",
    "PAUSED",
    "WAITING_FOR_DEPENDENCY",
    "WAITING_FOR_RESOURCE",
    "RETRYING",
    "RECOVERING",
    "BLOCKED",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "ARCHIVED",
)

YOUTUBE_23_SUBTASKS: tuple[str, ...] = (
    "01. Niche Research",
    "02. Topic Research",
    "03. Competitor Analysis",
    "04. Topic Selection",
    "05. Script Generation",
    "06. Fact-Checking",
    "07. Storyboard Generation",
    "08. Footage Research",
    "09. Footage Download",
    "10. Voice-over Generation",
    "11. Video Editing",
    "12. Motion Graphics",
    "13. Audio Engineering",
    "14. Subtitle Generation",
    "15. Thumbnail Generation",
    "16. Shorts Generation",
    "17. Video Rendering",
    "18. SEO Metadata Generation",
    "19. Quality Assurance",
    "20. YouTube Upload",
    "21. Scheduled Publishing",
    "22. Publishing Verification",
    "23. Analytics Monitoring",
)

_SECRET_REDACT_RE = __import__("re").compile(
    r"(AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z_-]{16,}|gsk_[0-9A-Za-z_-]{16,}|EAA[0-9A-Za-z]{20,}|GOCSPX-[0-9A-Za-z_-]{10,})"
)


def redact_secrets(text: str) -> str:
    return _SECRET_REDACT_RE.sub("[REDACTED]", str(text or ""))

QUEUE_NAMES: tuple[str, ...] = ("research", "ai_generation", "rendering", "publishing", "general")

_DB_LOCK = threading.RLock()


class TaskCancelledError(RuntimeError):
    """Raised immediately when an explicit owner cancellation or emergency stop is detected."""


class ReviewRequired(RuntimeError):
    """Owner action needed before execution can continue."""


class InsufficientResourcesError(RuntimeError):
    """Raised when disk space, RAM, or CPU headroom is insufficient to safely execute a task."""


class SystemResourceMonitor:
    """Monitors CPU, GPU (if available), RAM, and disk space to protect system stability and voice responsiveness."""

    def __init__(self, target_path: Path | str = ".", *, min_free_disk_gb: float = 0.5, max_ram_pct: float = 95.0) -> None:
        self.target_path = Path(target_path)
        self.min_free_disk_gb = min_free_disk_gb
        self.max_ram_pct = max_ram_pct

    def snapshot(self) -> dict[str, Any]:
        disk_free_gb = 0.0
        disk_used_pct = 0.0
        try:
            probe = self.target_path if self.target_path.exists() else Path(".")
            du = shutil.disk_usage(probe)
            disk_free_gb = round(du.free / (1024 ** 3), 2)
            disk_used_pct = round((du.used / max(1, du.total)) * 100.0, 1)
        except OSError:
            pass

        cpu_pct = 0.0
        ram_pct = 0.0
        try:
            import psutil  # type: ignore
            cpu_pct = round(float(psutil.cpu_percent(interval=0.05)), 1)
            ram_pct = round(float(psutil.virtual_memory().percent), 1)
        except Exception:
            try:
                load1 = os.getloadavg()[0]
                cores = max(1, os.cpu_count() or 1)
                cpu_pct = round(min(100.0, (load1 / cores) * 100.0), 1)
            except Exception:
                cpu_pct = 0.0
            try:
                if Path("/proc/meminfo").is_file():
                    mi = Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore")
                    vals = {}
                    for ln in mi.splitlines():
                        if ":" in ln:
                            k, v = ln.split(":", 1)
                            vals[k.strip()] = int(v.strip().split()[0])
                    if vals.get("MemTotal"):
                        avail = vals.get("MemAvailable", vals.get("MemFree", 0))
                        ram_pct = round((1.0 - (avail / vals["MemTotal"])) * 100.0, 1)
            except Exception:
                ram_pct = 0.0

        from modules.cloud_runtime import memory_pressure
        ram_pct = max(ram_pct, memory_pressure())
        gpu_available = bool(shutil.which("nvidia-smi"))
        return {
            "cpu_pct": cpu_pct,
            "ram_pct": ram_pct,
            "disk_free_gb": disk_free_gb,
            "disk_used_pct": disk_used_pct,
            "gpu_available": gpu_available,
            "cpu_cores": os.cpu_count() or 1,
            "disk_ok": disk_free_gb >= self.min_free_disk_gb,
            "ram_ok": ram_pct < self.max_ram_pct,
        }

    def check_capacity_for_queue(self, queue_name: str) -> tuple[bool, str, dict[str, Any]]:
        snap = self.snapshot()
        if queue_name in ("rendering", "publishing") and not snap["disk_ok"]:
            return False, f"Insufficient disk space: {snap['disk_free_gb']}GB free (minimum {self.min_free_disk_gb}GB required)", snap
        if not snap["ram_ok"]:
            return False, f"Memory pressure critical: {snap['ram_pct']}% RAM used", snap
        return True, "ok", snap


class PersistentTaskEngine:
    """
    Centralized SQLite-backed persistent task execution engine with:
    - Unique Task IDs & Idempotency deduplication
    - 13 exact task statuses
    - Stage-level durable checkpoints
    - Atomic worker leases & heartbeats
    - Emergency stop & explicit owner cancellation
    - Persistent owner notifications & state backups
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        resource_monitor: SystemResourceMonitor | None = None,
        failover_manager: ProviderFailoverManager | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_path = self.db_path.parent / "task_state_backup.json"
        self.resources = resource_monitor or SystemResourceMonitor(self.db_path.parent)
        self.failover = failover_manager or ProviderFailoverManager(self.settings)
        self._local = threading.local()
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Connect to SQLite with automatic transient retry on temporary database lock/connection errors."""
        conn: sqlite3.Connection | None = None
        last_exc: Exception | None = None
        for attempt in range(5):
            try:
                conn = sqlite3.connect(str(self.db_path), timeout=30.0)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA busy_timeout = 15000;")
                break
            except sqlite3.OperationalError as exc:
                last_exc = exc
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn = None
                if attempt < 4 and any(w in str(exc).lower() for w in ("locked", "busy", "unable to open", "disk i/o")):
                    time.sleep(0.1 * (2 ** attempt))
                    continue
                raise
        if conn is None:
            raise last_exc or sqlite3.OperationalError("Could not open SQLite database")
        with _DB_LOCK:
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS autonomous_tasks (
                    task_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    queue_name TEXT NOT NULL DEFAULT 'general',
                    task_type TEXT NOT NULL,
                    instructions TEXT NOT NULL DEFAULT '',
                    config_json TEXT NOT NULL DEFAULT '{}',
                    priority INTEGER NOT NULL DEFAULT 50,
                    status TEXT NOT NULL DEFAULT 'Queued',
                    progress_pct REAL NOT NULL DEFAULT 0.0,
                    current_stage TEXT NOT NULL DEFAULT 'queued',
                    completed_stages_json TEXT NOT NULL DEFAULT '[]',
                    dependencies_json TEXT NOT NULL DEFAULT '[]',
                    assets_json TEXT NOT NULL DEFAULT '{}',
                    output_path TEXT NOT NULL DEFAULT '',
                    active_provider TEXT NOT NULL DEFAULT '',
                    backup_provider TEXT NOT NULL DEFAULT '',
                    worker_id TEXT NOT NULL DEFAULT '',
                    lease_expires_at REAL NOT NULL DEFAULT 0.0,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    next_retry_at REAL NOT NULL DEFAULT 0.0,
                    estimated_remaining_sec REAL NOT NULL DEFAULT 0.0,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                    completed_at TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS task_checkpoints (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    stage_name TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    artifact_path TEXT NOT NULL DEFAULT '',
                    verified INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                    UNIQUE(task_id, stage_name)
                );
                CREATE TABLE IF NOT EXISTS task_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    level TEXT NOT NULL DEFAULT 'INFO',
                    stage TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                CREATE TABLE IF NOT EXISTS task_notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    task_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    acknowledged INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                CREATE TABLE IF NOT EXISTS worker_heartbeats (
                    worker_id TEXT PRIMARY KEY,
                    queue_name TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'idle',
                    current_task_id TEXT NOT NULL DEFAULT '',
                    cpu_pct REAL NOT NULL DEFAULT 0.0,
                    ram_pct REAL NOT NULL DEFAULT 0.0,
                    disk_free_gb REAL NOT NULL DEFAULT 0.0,
                    last_beat_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE TABLE IF NOT EXISTS task_workflows (
                    request_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                    nodes_json TEXT NOT NULL, created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS emergency_control (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    emergency_stop INTEGER NOT NULL DEFAULT 0,
                    reason TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                INSERT OR IGNORE INTO emergency_control(id, emergency_stop) VALUES(1, 0);
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'system',
                    task_id TEXT NOT NULL DEFAULT '',
                    resource TEXT NOT NULL DEFAULT '',
                    result TEXT NOT NULL DEFAULT 'ok',
                    details TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )
            # Non-destructive additive migrations for universal task metadata fields
            existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(autonomous_tasks)").fetchall()}
            migrations = [
                ("parent_task_id", "TEXT NOT NULL DEFAULT ''"),
                ("project_id", "TEXT NOT NULL DEFAULT ''"),
                ("task_name", "TEXT NOT NULL DEFAULT ''"),
                ("task_description", "TEXT NOT NULL DEFAULT ''"),
                ("category", "TEXT NOT NULL DEFAULT 'general'"),
                ("assigned_agent", "TEXT NOT NULL DEFAULT 'Edge Assistant'"),
                ("assigned_model", "TEXT NOT NULL DEFAULT ''"),
                ("input_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("output_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("remaining_steps_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("scheduled_for", "TEXT NOT NULL DEFAULT ''"),
                ("started_at", "TEXT NOT NULL DEFAULT ''"),
                ("actual_duration_sec", "REAL NOT NULL DEFAULT 0.0"),
                ("output_dir", "TEXT NOT NULL DEFAULT ''"),
                ("api_usage_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("production_cost_usd", "REAL NOT NULL DEFAULT 0.0"),
                ("error_history_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("retry_history_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("modification_history_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("archived", "INTEGER NOT NULL DEFAULT 0"),
            ]
            for col_name, col_def in migrations:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE autonomous_tasks ADD COLUMN {col_name} {col_def}")

            conn.execute("BEGIN IMMEDIATE")
            if "generation" not in {r[1] for r in conn.execute("PRAGMA table_info(autonomous_tasks)")}:
                conn.execute("ALTER TABLE autonomous_tasks ADD COLUMN generation INTEGER NOT NULL DEFAULT 0")
            conn.execute("CREATE INDEX IF NOT EXISTS task_ready ON autonomous_tasks(queue_name,status,next_retry_at)")

    def _guard(self, conn, task_id):
        claim = getattr(self._local, "claim", None)
        if claim is None:
            return
        conn.execute("BEGIN IMMEDIATE")
        if task_id != claim[0] or not conn.execute("""
                SELECT 1 FROM autonomous_tasks WHERE task_id=? AND generation=? AND worker_id=?
                AND lease_expires_at>? AND (SELECT emergency_stop FROM emergency_control WHERE id=1)=0
                """, (*claim, time.time())).fetchone():
            raise TaskCancelledError("Worker no longer owns this task")

    # ------------------------------------------------------------------
    # Emergency Stop & Owner Controls
    # ------------------------------------------------------------------
    def set_emergency_stop(self, active: bool, reason: str = "") -> dict[str, Any]:
        with self.connect() as conn:
            if active and conn.execute("SELECT 1 FROM sqlite_master WHERE name='desktop_jobs'").fetchone():
                conn.execute("UPDATE desktop_jobs SET status='cancelled' WHERE status IN ('pending','offered')")
            conn.execute(
                "UPDATE emergency_control SET emergency_stop=?, reason=?, updated_at=datetime('now','localtime') WHERE id=1",
                (1 if active else 0, reason[:240]),
            )
        if active:
            self.notify("emergency_stop", "", "Emergency Stop Activated", reason or "Owner activated emergency stop.")
        return self.get_emergency_stop()

    def get_emergency_stop(self) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT emergency_stop, reason, updated_at FROM emergency_control WHERE id=1").fetchone()
            return {"active": bool(row["emergency_stop"]), "reason": row["reason"], "updated_at": row["updated_at"]}

    # ------------------------------------------------------------------
    # Task Creation, Deduplication & Inspection
    # ------------------------------------------------------------------
    def create_task(
        self,
        task_type: str,
        instructions: str,
        *,
        queue_name: str = "general",
        config: dict[str, Any] | None = None,
        priority: int = 50,
        dependencies: list[str] | None = None,
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        """Persist a new task atomically before execution; prevents duplicate task execution via idempotency_key."""
        if task_type == "facebook_automation":
            config = dict(config or {}, dry_at_accept=bool(self.settings.dry_run), page_at_accept=self.settings.fb_page_id)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return self._insert_task(conn,task_type,instructions,queue_name,config,priority,dependencies,idempotency_key)

    @staticmethod
    def _insert_task(conn,task_type,instructions,queue_name,config,priority,dependencies,idempotency_key):
        qname = queue_name if queue_name in QUEUE_NAMES else "general"
        prio = max(1, min(100, int(priority)))
        cfg_json = json.dumps(config or {}, ensure_ascii=False, sort_keys=True)
        deps_json = json.dumps(dependencies or [], ensure_ascii=False)
        idem = (idempotency_key or "").strip() or None

        if idem:
            existing = conn.execute("SELECT * FROM autonomous_tasks WHERE idempotency_key = ?", (idem,)).fetchone()
            if existing:
                res = dict(existing)
                res["deduplicated"] = True
                return res

        if not instructions.strip():
            raise ValueError("Instructions required")
        for dep in dependencies or []:
            if not conn.execute("SELECT 1 FROM autonomous_tasks WHERE task_id=?", (dep,)).fetchone():
                raise ValueError("Unknown dependency")
        task_id = f"TSK-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
        conn.execute(
            """
            INSERT INTO autonomous_tasks (
                task_id, idempotency_key, queue_name, task_type, instructions,
                config_json, priority, status, current_stage, dependencies_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'Queued', 'queued', ?)
            """,
            (task_id, idem, qname, task_type, instructions, cfg_json, prio, deps_json),
        )
        conn.execute(
            "INSERT INTO task_logs (task_id, level, stage, message) VALUES (?, 'INFO', 'queued', ?)",
            (task_id, f"Task accepted into '{qname}' queue (priority={prio})"),
        )
        row = conn.execute("SELECT * FROM autonomous_tasks WHERE task_id = ?", (task_id,)).fetchone()
        res = dict(row)
        res["deduplicated"] = False
        return res

    def submit_workflow(self, request_key, nodes):
        """Persist a complete DAG in one transaction. Dependencies refer to local node names."""
        routes = {"research":"research","ai_generation":"ai_generation","video_production":"rendering"}
        if not request_key.strip() or not 1 <= len(nodes) <= 100:
            raise ValueError("Provide a workflow key and 1 to 100 steps")
        graph = {}
        for name,node in nodes.items():
            deps = node.get("dependencies",[])
            if not name.strip() or node["task_type"] not in routes or any(d not in nodes for d in deps):
                raise ValueError("Invalid workflow step or dependency")
            graph[name] = deps
        order = list(TopologicalSorter(graph).static_order())
        fingerprint = hashlib.sha256(json.dumps(nodes,sort_keys=True).encode()).hexdigest()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute("SELECT * FROM task_workflows WHERE request_key=?", (request_key,)).fetchone()
            if prior:
                if prior["fingerprint"] != fingerprint:
                    raise ValueError("Workflow key already used with a different plan")
                return json.loads(prior["nodes_json"])
            ids = {}
            for name in order:
                node = nodes[name]
                kind = node["task_type"]
                task = self._insert_task(conn,kind,node["instructions"],routes[kind],{},
                                         node.get("priority",50),[ids[d] for d in graph[name]],"")
                ids[name] = task["task_id"]
            conn.execute("INSERT INTO task_workflows VALUES (?,?,?,?)",
                         (request_key,fingerprint,json.dumps(ids),time.time()))
            return ids

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM autonomous_tasks WHERE task_id = ?", (task_id,)).fetchone()
            return dict(row) if row else None

    def list_tasks(self, *, status: str = "", queue_name: str = "", limit: int = 100) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if queue_name:
            clauses.append("queue_name = ?")
            params.append(queue_name)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM autonomous_tasks {where} ORDER BY priority DESC, created_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def update_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        progress_pct: float | None = None,
        current_stage: str | None = None,
        active_provider: str | None = None,
        backup_provider: str | None = None,
        output_path: str | None = None,
        assets: dict[str, Any] | None = None,
        estimated_remaining_sec: float | None = None,
        last_error: str | None = None,
        next_retry_at: float | None = None,
        retry_count: int | None = None,
    ) -> None:
        sets: list[str] = ["updated_at = datetime('now', 'localtime')"]
        params: list[Any] = []
        if status is not None:
            if status not in TASK_STATUSES:
                raise ValueError(f"Invalid task status: {status}")
            sets.append("status = ?")
            params.append(status)
            if status not in ("Running","Processing","Rendering","Switching API","Validating"):
                sets.extend(["worker_id = ''", "lease_expires_at = 0"])
            if status == "Completed":
                sets.append("completed_at = datetime('now', 'localtime')")
                sets.append("progress_pct = 100.0")
        if progress_pct is not None:
            sets.append("progress_pct = ?")
            params.append(round(max(0.0, min(100.0, float(progress_pct))), 1))
        if current_stage is not None:
            sets.append("current_stage = ?")
            params.append(current_stage)
        if active_provider is not None:
            sets.append("active_provider = ?")
            params.append(active_provider)
        if backup_provider is not None:
            sets.append("backup_provider = ?")
            params.append(backup_provider)
        if output_path is not None:
            sets.append("output_path = ?")
            params.append(output_path)
        if assets is not None:
            sets.append("assets_json = ?")
            params.append(json.dumps(assets, ensure_ascii=False))
        if estimated_remaining_sec is not None:
            sets.append("estimated_remaining_sec = ?")
            params.append(max(0.0, float(estimated_remaining_sec)))
        if last_error is not None:
            sets.append("last_error = ?")
            params.append(last_error[:400])
        if next_retry_at is not None:
            sets.append("next_retry_at = ?")
            params.append(float(next_retry_at))
        if retry_count is not None:
            sets.append("retry_count = ?")
            params.append(int(retry_count))

        params.append(task_id)
        with self.connect() as conn:
            self._guard(conn, task_id)
            conn.execute(f"UPDATE autonomous_tasks SET {', '.join(sets)} WHERE task_id = ?", params)

    def log(self, task_id: str, message: str, *, level: str = "INFO", stage: str = "") -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO task_logs (task_id, level, stage, message) VALUES (?, ?, ?, ?)",
                (task_id, level.upper(), stage, message[:500]),
            )

    def get_logs(self, task_id: str, limit: int = 80) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM task_logs WHERE task_id = ? ORDER BY id DESC LIMIT ?", (task_id, limit)
                ).fetchall()
            ]

    # ------------------------------------------------------------------
    # Durable Stage Checkpoints
    # ------------------------------------------------------------------
    def save_checkpoint(self, task_id: str, stage_name: str, payload: dict[str, Any], artifact_path: str = "") -> None:
        with self.connect() as conn:
            self._guard(conn, task_id)
            conn.execute(
                """
                INSERT INTO task_checkpoints (task_id, stage_name, payload_json, artifact_path, verified)
                VALUES (?, ?, ?, ?, 1)
                ON CONFLICT(task_id, stage_name) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    artifact_path = excluded.artifact_path,
                    verified = 1,
                    created_at = datetime('now', 'localtime')
                """,
                (task_id, stage_name, json.dumps(payload, ensure_ascii=False), artifact_path),
            )
            stages = [
                r["stage_name"]
                for r in conn.execute(
                    "SELECT stage_name FROM task_checkpoints WHERE task_id = ? AND verified = 1 ORDER BY id ASC",
                    (task_id,),
                ).fetchall()
            ]
            conn.execute(
                "UPDATE autonomous_tasks SET completed_stages_json = ?, updated_at = datetime('now', 'localtime') WHERE task_id = ?",
                (json.dumps(stages, ensure_ascii=False), task_id),
            )

    def get_checkpoints(self, task_id: str) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM task_checkpoints WHERE task_id = ? AND verified = 1 ORDER BY id ASC", (task_id,)
            ).fetchall()
            out: dict[str, dict[str, Any]] = {}
            for r in rows:
                out[r["stage_name"]] = {
                    "stage_name": r["stage_name"],
                    "payload": json.loads(r["payload_json"] or "{}"),
                    "artifact_path": r["artifact_path"],
                    "created_at": r["created_at"],
                }
            return out

    def check_not_cancelled(self, task_id: str) -> None:
        """Raise TaskCancelledError immediately if the owner cancelled this task or activated Emergency Stop."""
        if self.get_emergency_stop()["active"]:
            raise TaskCancelledError("Emergency stop is active.")
        t = self.get_task(task_id)
        claim = getattr(self._local, "claim", None)
        if claim and (not t or (task_id,t["generation"],t["worker_id"]) != claim or t["lease_expires_at"] <= time.time()):
            raise TaskCancelledError("Lease revoked")
        if not t or t["status"] == "Cancelled":
            raise TaskCancelledError(f"Task {task_id} was cancelled by owner.")
        if t["status"] == "Paused":
            raise TaskCancelledError(f"Task {task_id} was paused by owner.")

    # ------------------------------------------------------------------
    # Persistent Audit Logs (Secret-Redacted) & Advanced Task Management
    # ------------------------------------------------------------------
    def record_audit(
        self,
        action: str,
        *,
        source: str = "system",
        task_id: str = "",
        resource: str = "",
        result: str = "ok",
        details: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO audit_logs (action, source, task_id, resource, result, details) VALUES (?, ?, ?, ?, ?, ?)",
                (action, source, task_id, resource[:200], result[:80], redact_secrets(details)[:500]),
            )

    def list_audit_logs(self, limit: int = 100, action: str = "") -> list[dict[str, Any]]:
        where = "WHERE action = ?" if action else ""
        params: list[Any] = [action, int(limit)] if action else [int(limit)]
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(f"SELECT * FROM audit_logs {where} ORDER BY id DESC LIMIT ?", params).fetchall()]

    def create_subtasks(self, parent_task_id: str, subtask_names: list[str] | tuple[str, ...] = YOUTUBE_23_SUBTASKS) -> list[dict[str, Any]]:
        """Divide a complex parent task into structured persistent subtasks linked by parent_task_id."""
        parent = self.get_task(parent_task_id)
        if not parent:
            raise ValueError(f"Parent task not found: {parent_task_id}")
        created: list[dict[str, Any]] = []
        prev_id = ""
        for idx, name in enumerate(subtask_names, 1):
            deps = [prev_id] if prev_id else []
            sub = self.create_task(
                task_type="subtask",
                instructions=name,
                queue_name=parent["queue_name"],
                priority=int(parent["priority"]),
                dependencies=deps,
                idempotency_key=f"sub:{parent_task_id}:{idx}",
            )
            with self.connect() as conn:
                conn.execute(
                    "UPDATE autonomous_tasks SET parent_task_id=?, project_id=?, task_name=?, category=? WHERE task_id=?",
                    (parent_task_id, parent.get("project_id") or parent_task_id, name, parent.get("category") or "subtask", sub["task_id"]),
                )
            prev_id = sub["task_id"]
            created.append(self.get_task(sub["task_id"]) or sub)
        self.record_audit("subtasks_created", task_id=parent_task_id, details=f"Created {len(created)} structured subtasks")
        return created

    def get_subtask_tree(self, parent_task_id: str) -> dict[str, Any]:
        """Return all child subtasks and calculate overall parent progress strictly from actual completed subtasks."""
        with self.connect() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM autonomous_tasks WHERE parent_task_id = ? ORDER BY created_at ASC, task_id ASC",
                    (parent_task_id,),
                ).fetchall()
            ]
        total = len(rows)
        done = sum(1 for r in rows if r["status"] in ("Completed", "COMPLETED"))
        pct = round((done / total) * 100.0, 1) if total else 0.0
        return {"parent_task_id": parent_task_id, "total_subtasks": total, "completed_subtasks": done, "progress_pct": pct, "subtasks": rows}

    def edit_task(
        self,
        task_id: str,
        updates: dict[str, Any],
        *,
        source: str = "owner",
    ) -> dict[str, Any]:
        """
        State-aware task editing:
        - Pending/Queued/Scheduled/Paused: apply immediately + record modification history.
        - Running/Processing/Rendering: save safe modifications for next checkpoint without corrupting active stage.
        - Completed: preserve original result untouched and create a new versioned revision task!
        """
        t = self.get_task(task_id)
        if not t:
            raise ValueError(f"Task not found: {task_id}")

        if t["status"] in ("Completed", "COMPLETED"):
            new_cfg = json.loads(t.get("config_json") or "{}")
            new_cfg.update(updates.get("config") or {})
            new_cfg["revised_from_task_id"] = task_id
            rev = self.create_task(
                task_type=t["task_type"],
                instructions=str(updates.get("instructions") or t["instructions"]),
                queue_name=t["queue_name"],
                config=new_cfg,
                priority=int(updates.get("priority") or t["priority"]),
            )
            with self.connect() as conn:
                conn.execute(
                    "UPDATE autonomous_tasks SET parent_task_id=?, task_name=?, assigned_agent=?, assigned_model=?, output_dir=? WHERE task_id=?",
                    (
                        task_id,
                        str(updates.get("task_name") or f"{t.get('task_name') or t['task_type']} (Revision)"),
                        str(updates.get("assigned_agent") or t.get("assigned_agent") or "Edge Assistant"),
                        str(updates.get("assigned_model") or t.get("assigned_model") or ""),
                        str(updates.get("output_dir") or t.get("output_dir") or ""),
                        rev["task_id"],
                    ),
                )
            self.record_audit("task_revision_created", source=source, task_id=rev["task_id"], resource=task_id, details=f"Preserved completed {task_id}; created revision {rev['task_id']}")
            return {"mode": "new_revision", "original_task_id": task_id, "task": self.get_task(rev["task_id"])}

        allowed_cols = {
            "task_name", "task_description", "instructions", "priority",
            "assigned_agent", "assigned_model", "scheduled_for", "output_dir", "category",
        }
        mod_hist = json.loads(t.get("modification_history_json") or "[]")
        mod_hist.append({
            "at": datetime.now().isoformat(),
            "source": source,
            "status_at_edit": t["status"],
            "fields": sorted(updates.keys()),
        })
        sets = ["modification_history_json = ?", "updated_at = datetime('now', 'localtime')"]
        params: list[Any] = [json.dumps(mod_hist, ensure_ascii=False)]
        for k, v in updates.items():
            if k in allowed_cols:
                sets.append(f"{k} = ?")
                params.append(int(v) if k == "priority" else str(v))
            elif k == "config" and isinstance(v, dict):
                merged = json.loads(t.get("config_json") or "{}")
                merged.update(v)
                sets.append("config_json = ?")
                params.append(json.dumps(merged, ensure_ascii=False))
        params.append(task_id)
        with self.connect() as conn:
            conn.execute(f"UPDATE autonomous_tasks SET {', '.join(sets)} WHERE task_id = ?", params)
        self.log(task_id, f"Task edited ({', '.join(sorted(updates.keys()))}) while {t['status']}", stage=t["current_stage"])
        self.record_audit("task_modified", source=source, task_id=task_id, details=f"Edited fields: {', '.join(sorted(updates.keys()))}")
        return {"mode": "applied_at_checkpoint" if t["status"] in ("Running", "Processing", "Rendering") else "applied_immediately", "task": self.get_task(task_id)}

    def duplicate_task(self, task_id: str) -> dict[str, Any]:
        t = self.get_task(task_id)
        if not t:
            raise ValueError(f"Task not found: {task_id}")
        dup = self.create_task(
            task_type=t["task_type"],
            instructions=t["instructions"],
            queue_name=t["queue_name"],
            config=json.loads(t.get("config_json") or "{}"),
            priority=int(t["priority"]),
        )
        self.record_audit("task_duplicated", source="owner", task_id=dup["task_id"], resource=task_id)
        return dup

    def archive_task(self, task_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            conn.execute("UPDATE autonomous_tasks SET status='ARCHIVED', archived=1, updated_at=datetime('now','localtime') WHERE task_id=?", (task_id,))
        self.record_audit("task_archived", source="owner", task_id=task_id)
        return self.get_task(task_id) or {}

    def export_task_data(self, task_id: str) -> dict[str, Any]:
        t = self.get_task(task_id)
        if not t:
            raise ValueError(f"Task not found: {task_id}")
        return {
            "task": t,
            "checkpoints": self.get_checkpoints(task_id),
            "logs": self.get_logs(task_id, limit=200),
            "subtasks": self.get_subtask_tree(task_id),
            "exported_at": datetime.now().isoformat(),
        }

    # ------------------------------------------------------------------
    # Task Control Actions (Start / Pause / Resume / Retry / Cancel / Priority)
    # ------------------------------------------------------------------
    def control_task(self, task_id: str, action: str, *, priority: int | None = None) -> dict[str, Any]:
        t = self.get_task(task_id)
        if not t:
            raise ValueError(f"Task not found: {task_id}")
        act = action.strip().lower()
        if act in ("pause","cancel","start","resume","retry"):
            target = {"pause":"Paused","cancel":"Cancelled"}.get(act,"Queued")
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                changed = conn.execute("""
                    UPDATE autonomous_tasks SET status=?, worker_id='', lease_expires_at=0,
                    next_retry_at=0, updated_at=datetime('now','localtime')
                    WHERE task_id=? AND status NOT IN ('Completed','Cancelled')
                    AND (?!='Queued' OR worker_id='')
                """, (target,task_id,target)).rowcount
                if changed:
                    conn.execute("INSERT INTO task_logs(task_id,level,stage,message) VALUES (?,'INFO','control',?)",
                                 (task_id,"Owner requested "+act))
        elif act == "priority" and priority is not None:
            prio = max(1, min(100, int(priority)))
            with self.connect() as conn:
                conn.execute("UPDATE autonomous_tasks SET priority=?, updated_at=datetime('now','localtime') WHERE task_id=?", (prio, task_id))
            self.log(task_id, f"Priority updated to {prio}.", stage=t["current_stage"])
        else:
            raise ValueError(f"Unsupported control action: {action}")
        return self.get_task(task_id) or t

    # ------------------------------------------------------------------
    # Atomic Lease Claiming, Worker Heartbeats & Self-Healing Recovery
    # ------------------------------------------------------------------
    def _dependencies_satisfied(self, conn, row):
        try:
            deps = json.loads(row["dependencies_json"])
            if not isinstance(deps,list) or not all(isinstance(d,str) for d in deps):
                raise ValueError()
        except (TypeError,ValueError):
            deps = [""]
        ready = True
        for dep in deps:
            parent = conn.execute("SELECT status FROM autonomous_tasks WHERE task_id=?", (dep,)).fetchone()
            if not parent or parent["status"] == "Cancelled":
                conn.execute("UPDATE autonomous_tasks SET status='Paused',last_error=? WHERE task_id=?",
                             ("Missing or cancelled prerequisite: "+dep,row["task_id"]))
                return False
            ready = ready and parent["status"] == "Completed"
        return ready

    def claim_next_task(self, queue_name: str, worker_id: str, lease_sec: float = 120.0) -> dict[str, Any] | None:
        """Atomically claim the highest-priority runnable task for a specific queue with worker lease."""
        if self.get_emergency_stop()["active"]:
            return None
        now = time.time()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT emergency_stop FROM emergency_control WHERE id=1").fetchone()[0]:
                return None
            rows = conn.execute(
                """
                SELECT * FROM autonomous_tasks
                WHERE queue_name = ?
                  AND status IN ('Queued', 'Retrying', 'Recovering')
                  AND next_retry_at <= ?
                ORDER BY priority DESC, created_at ASC
                """,
                (queue_name, now),
            )
            for r in rows:
                if not self._dependencies_satisfied(conn, r):
                    continue
                conn.execute(
                    """
                    UPDATE autonomous_tasks
                    SET status = 'Running', generation=generation+1, worker_id = ?, lease_expires_at = ?, updated_at = datetime('now', 'localtime')
                    WHERE task_id = ?
                    """,
                    (worker_id, now + lease_sec, r["task_id"]),
                )
                return dict(conn.execute("SELECT * FROM autonomous_tasks WHERE task_id = ?", (r["task_id"],)).fetchone())
        return None

    def renew_lease(self, task_id, worker_id, lease_sec=120.0, *, generation):
        with self.connect() as conn:
            now = time.time()
            return conn.execute("""
                UPDATE autonomous_tasks SET lease_expires_at=?
                WHERE task_id=? AND worker_id=? AND generation=? AND lease_expires_at>?
                AND (SELECT emergency_stop FROM emergency_control WHERE id=1)=0
            """,(now+lease_sec,task_id,worker_id,generation,now)).rowcount == 1

    def record_worker_heartbeat(self, worker_id: str, queue_name: str, status: str, current_task_id: str = "") -> None:
        snap = self.resources.snapshot()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO worker_heartbeats (worker_id, queue_name, status, current_task_id, cpu_pct, ram_pct, disk_free_gb, last_beat_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(worker_id) DO UPDATE SET
                    status = excluded.status,
                    current_task_id = excluded.current_task_id,
                    cpu_pct = excluded.cpu_pct,
                    ram_pct = excluded.ram_pct,
                    disk_free_gb = excluded.disk_free_gb,
                    last_beat_at = excluded.last_beat_at
                """,
                (worker_id, queue_name, status, current_task_id, snap["cpu_pct"], snap["ram_pct"], snap["disk_free_gb"], time.time()),
            )

    def self_heal_cycle(self) -> dict[str, int]:
        """
        Continuous self-healing sweep:
        1. Recovers tasks left in Running/Processing/Rendering/Validating/Switching API after server crash or dead worker lease.
        2. Automatically resumes 'Waiting for Credits' tasks when any compatible AI provider recovers.
        3. Automatically resumes 'Waiting for Resources' tasks when disk/RAM recovers.
        4. Writes atomic JSON task-state backup.
        """
        now = time.time()
        repaired = {"stale_leases_recovered": 0, "credits_resumed": 0, "resources_resumed": 0}
        if self.get_emergency_stop()["active"]:
            return repaired

        # 1. Recover expired/crashed worker leases (server restart or crashed worker)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            stale = conn.execute(
                """
                SELECT task_id, current_stage, worker_id FROM autonomous_tasks
                WHERE status IN ('Running', 'Processing', 'Rendering', 'Switching API', 'Validating')
                  AND lease_expires_at > 0 AND lease_expires_at < ?
                """,
                (now,),
            ).fetchall()
            for r in stale:
                conn.execute(
                    """
                    UPDATE autonomous_tasks
                    SET status = 'Recovering', worker_id = '', lease_expires_at = 0.0,
                        next_retry_at = ?, retry_count = retry_count + 1,
                        last_error = 'Worker lease expired or server restarted; auto-recovering from checkpoint',
                        updated_at = datetime('now', 'localtime')
                    WHERE task_id = ?
                    """,
                    (now, r["task_id"]),
                )
                conn.execute(
                    "INSERT INTO task_logs (task_id, level, stage, message) VALUES (?, 'WARNING', ?, ?)",
                    (r["task_id"], r["current_stage"], f"Recovered abandoned worker lease ({r['worker_id']}); resuming from checkpoint."),
                )
                repaired["stale_leases_recovered"] += 1

        for _ in range(repaired["stale_leases_recovered"]):
            self.notify("task_recovered", "", "Task Auto-Recovered", "Unfinished task recovered from checkpoint after worker interruption.")

        # 2. Resume Waiting for Credits when any provider is healthy again
        if getattr(self, "reload_settings", None):
            current = self.reload_settings()
            if current.db_path.resolve() == self.db_path.resolve():
                self.failover.settings = current
        snap_prov = self.failover.get_dashboard_snapshot()
        if snap_prov["active_provider"] != "none":
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                waiting_cr = conn.execute("SELECT task_id FROM autonomous_tasks WHERE status IN ('Waiting for Credits','Waiting for Provider')").fetchall()
                for r in waiting_cr:
                    conn.execute(
                        "UPDATE autonomous_tasks SET status = 'Recovering', next_retry_at = 0.0, updated_at = datetime('now','localtime') WHERE task_id = ?",
                        (r["task_id"],),
                    )
                    conn.execute(
                        "INSERT INTO task_logs (task_id, level, stage, message) VALUES (?, 'INFO', 'recovery', ?)",
                        (r["task_id"], f"Provider '{snap_prov['active_provider']}' recovered; automatically resuming task."),
                    )
                    repaired["credits_resumed"] += 1

        # 3. Resume Waiting for Resources when disk/RAM are healthy again
        res_snap = self.resources.snapshot()
        if res_snap["disk_ok"] and res_snap["ram_ok"]:
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                waiting_res = conn.execute("SELECT task_id FROM autonomous_tasks WHERE status = 'Waiting for Resources'").fetchall()
                for r in waiting_res:
                    conn.execute(
                        "UPDATE autonomous_tasks SET status = 'Recovering', next_retry_at = 0.0, updated_at = datetime('now','localtime') WHERE task_id = ?",
                        (r["task_id"],),
                    )
                    conn.execute(
                        "INSERT INTO task_logs (task_id, level, stage, message) VALUES (?, 'INFO', 'recovery', 'System resources restored; automatically resuming task.')",
                        (r["task_id"],),
                    )
                    repaired["resources_resumed"] += 1

        self.backup_state_atomic()
        return repaired

    def backup_state_atomic(self) -> Path:
        """Atomically persist a durable JSON backup of all active/recent task states."""
        payload = {
            "backed_up_at": datetime.now().isoformat(),
            "tasks": self.list_tasks(limit=200),
        }
        tmp = self.backup_path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf8") as handle:
            json.dump(payload,handle,ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.backup_path)
        return self.backup_path

    # ------------------------------------------------------------------
    # Intelligent Notification System
    # ------------------------------------------------------------------
    def notify(self, event_type: str, task_id: str, title: str, message: str, *, send_telegram: bool = True) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO task_notifications (event_type, task_id, title, message) VALUES (?, ?, ?, ?)",
                (event_type, task_id or "", title[:120], message[:500]),
            )
            if task_id and conn.execute("SELECT 1 FROM autonomous_tasks WHERE task_id=? AND task_type='learning_digest'", (task_id,)).fetchone():
                send_telegram = False
        if send_telegram and not self.settings.dry_run and self.settings.telegram_bot_token and self.settings.telegram_chat_id:
            try:
                requests.post(
                    f"https://api.telegram.org/bot{self.settings.telegram_bot_token}/sendMessage",
                    json={"chat_id": self.settings.telegram_chat_id, "text": f"🔔 {title}\n{message[:400]}"},
                    timeout=5,
                )
            except Exception:
                pass

    def list_notifications(self, limit: int = 30, unacked_only: bool = False) -> list[dict[str, Any]]:
        where = "WHERE acknowledged = 0" if unacked_only else ""
        with self.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(f"SELECT * FROM task_notifications {where} ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            ]

    def dashboard_summary(self) -> dict[str, Any]:
        counts: dict[str, int] = {st: 0 for st in TASK_STATUSES}
        with self.connect() as conn:
            counts.update(dict(conn.execute("SELECT status,count(*) FROM autonomous_tasks GROUP BY status")))
            workers = [dict(r) for r in conn.execute("SELECT * FROM worker_heartbeats WHERE last_beat_at>? ORDER BY queue_name, worker_id", (time.time()-75,))]
            retried, recovered = conn.execute("""
                SELECT count(*),count(CASE WHEN status='Completed' THEN 1 END)
                FROM autonomous_tasks WHERE retry_count>0
            """).fetchone()
        return {
            "total": sum(counts.values()),
            "retried_tasks": retried,
            "completed_after_retry": recovered,
            "busy_workers": sum(w["status"]=="busy" for w in workers),
            "active": counts["Running"] + counts["Processing"] + counts["Rendering"] + counts["Validating"] + counts["Switching API"],
            "pending": counts["Queued"],
            "completed": counts["Completed"],
            "recovering": counts["Recovering"],
            "rendering": counts["Rendering"],
            "retrying": counts["Retrying"],
            "waiting": counts["Waiting for Resources"] + counts["Waiting for Credits"] + counts["Waiting for Provider"] + counts["Paused"],
            "cancelled": counts["Cancelled"],
            "counts": counts,
            "resources": self.resources.snapshot(),
            "providers": self.failover.get_dashboard_snapshot(),
            "workers": workers,
            "emergency_stop": self.get_emergency_stop(),
            "notifications": self.list_notifications(limit=15),
        }


class ParallelTaskPool:
    """
    Resource-aware multi-queue background worker pool.
    Runs dedicated workers for research, ai_generation, rendering, publishing, and general queues
    so heavy video rendering NEVER blocks voice commands, research, or new task acceptance.
    """

    def __init__(
        self,
        engine: PersistentTaskEngine,
        handlers: dict[str, Callable[[dict[str, Any], PersistentTaskEngine], dict[str, Any]]],
        *,
        poll_interval_sec: float = 0.5,
        backoff_base_sec: float = 1.0,
    ) -> None:
        self.engine = engine
        self.handlers = handlers
        self.poll_interval_sec = poll_interval_sec
        self.backoff_base_sec = backoff_base_sec
        self._stop = threading.Event()
        self.heartbeat_interval = 20.0
        self._threads: list[threading.Thread] = []

    def execute_one_task(self, task: dict[str, Any], worker_id: str) -> str:
        tid = task["task_id"]
        stop = threading.Event()
        self.engine._local.claim = (tid, task["generation"], worker_id)
        def heartbeat():
            while not stop.wait(self.heartbeat_interval):
                try:
                    if not self.engine.renew_lease(tid, worker_id, generation=task["generation"]):
                        return
                    self.engine.record_worker_heartbeat(worker_id, task["queue_name"], "busy", tid)
                except Exception:
                    logger.exception("Could not refresh lease for %s", tid)
        try:
            if not self.engine.renew_lease(tid, worker_id, generation=task["generation"]):
                return self.engine.get_task(tid)["status"]
            threading.Thread(target=heartbeat, daemon=True).start()
            return self._dispatch(task, worker_id)
        except TaskCancelledError:
            return self.engine.get_task(tid)["status"]
        finally:
            stop.set()
            self.engine._local.claim = None

    def _dispatch(self, task, worker_id):
        """Execute a single claimed task with resource checks, failover handling, retry backoff, and cancellation guard."""
        tid = task["task_id"]
        qname = task["queue_name"]
        self.engine.record_worker_heartbeat(worker_id, qname, "busy", tid)

        # Resource gate before starting heavy work
        ok_res, res_reason, _ = self.engine.resources.check_capacity_for_queue(qname)
        if not ok_res:
            self.engine.update_task(tid, status="Waiting for Resources", last_error=res_reason, next_retry_at=time.time() + 15.0)
            self.engine.log(tid, res_reason, level="WARNING", stage="resource_check")
            self.engine.notify("resource_critical", tid, "Critical Resource Limit", res_reason)
            self.engine.record_worker_heartbeat(worker_id, qname, "idle", "")
            return "Waiting for Resources"

        handler = self.handlers.get(task["task_type"]) or self.handlers.get("default")
        if not handler:
            self.engine.update_task(tid, status="Paused", last_error=f"No handler registered for task_type={task['task_type']}")
            self.engine.notify("config_error", tid, "Missing Task Handler", f"Unknown task type: {task['task_type']}")
            self.engine.record_worker_heartbeat(worker_id, qname, "idle", "")
            return "Paused"

        try:
            self.engine.check_not_cancelled(tid)
            result = handler(task, self.engine)
            self.engine.check_not_cancelled(tid)
            if not isinstance(result,dict) or not (result.get("assets") or result.get("output_path")):
                raise ReviewRequired("Handler returned no deliverable")
            self.engine.update_task(
                tid,
                status="Completed",
                progress_pct=100.0,
                current_stage="completed",
                output_path=str((result or {}).get("output_path") or task.get("output_path") or ""),
                assets=(result or {}).get("assets"),
                estimated_remaining_sec=0.0,
                last_error="",
            )
            self.engine.log(tid, "Task completed.", stage="completed")
            self.engine.notify("task_completed", tid, f"Task Completed ({task['task_type']})", f"Task {tid} finished successfully.")
            return "Completed"
        except TaskCancelledError as exc:
            cur = self.engine.get_task(tid)
            final_st = cur["status"] if cur else "Cancelled"
            self.engine.log(tid, str(exc), level="WARNING", stage="cancelled")
            return final_st
        except (BudgetExceeded, BudgetUnavailable) as exc:
            self.engine.update_task(tid, status="Retrying", retry_count=task["retry_count"]+1,
                                    last_error="Local request limit or unavailable quota store",
                                    next_retry_at=time.time()+getattr(exc,"seconds",60))
            return "Retrying"
        except ReviewRequired as exc:
            self.engine.update_task(tid, status="Paused", last_error=str(exc))
            self.engine.notify("review", tid, "Task needs review", str(exc))
            return "Paused"
        except AllProvidersUnavailableError as exc:
            target_st = "Waiting for Credits" if exc.credits_exhausted else "Waiting for Provider"
            delay = min(120.0, self.backoff_base_sec * (2 ** min(int(task["retry_count"]), 4)) + random.uniform(0.1, 0.5))
            self.engine.update_task(
                tid,
                status=target_st,
                retry_count=int(task["retry_count"]) + 1,
                next_retry_at=time.time() + delay,
                last_error=str(exc),
            )
            self.engine.log(tid, f"Persisted in '{target_st}': {exc}", level="WARNING", stage="provider_wait")
            self.engine.notify(
                "credits_exhausted" if exc.credits_exhausted else "all_providers_down",
                tid,
                "AI Providers Unavailable — Task Persisted",
                f"Task {tid} safely persisted in {target_st} and will auto-resume when providers recover.",
            )
            return target_st
        except InsufficientResourcesError as exc:
            self.engine.update_task(tid, status="Waiting for Resources", last_error=str(exc), next_retry_at=time.time() + 15.0)
            self.engine.log(tid, str(exc), level="WARNING", stage="resource_wait")
            self.engine.notify("resource_critical", tid, "Insufficient System Resources", str(exc))
            return "Waiting for Resources"
        except Exception as exc:
            retries = int(task["retry_count"]) + 1
            delay = min(900.0, self.backoff_base_sec * (2 ** min(retries - 1, 10)) + random.uniform(0.05, 0.35))
            delay = max(delay, getattr(exc, "seconds", 0) or 0)
            # Never abandon recoverable tasks: retry with jittered exponential backoff; after 5 rapid tries move to Recovering queue
            next_status = "Retrying" if retries <= 5 else "Recovering"
            from modules.media_engine import MissingVisuals
            from modules.narration_quality import UnusableSpeech
            from modules.video_providers import ProvidersWaiting
            reason = type(exc).__name__
            if isinstance(exc,MissingVisuals) and getattr(exc,"stock_reset",0):
                delay = exc.stock_reset
                reason = f"Pixabay quota reset in {delay}s. " + str(exc)[:200]
            elif isinstance(exc,(MissingVisuals,UnusableSpeech)):
                reason = str(exc)[:240]
            elif isinstance(exc,ProvidersWaiting):
                reason = "Speech or media service unavailable"
            self.engine.update_task(
                tid,
                status=next_status,
                retry_count=retries,
                next_retry_at=time.time() + delay,
                last_error=reason,
            )
            self.engine.log(tid, f"Recoverable failure (#{retries}): {reason} — retrying in {delay:.1f}s", level="WARNING", stage=task["current_stage"])
            return next_status
        finally:
            self.engine.record_worker_heartbeat(worker_id, qname, "idle", "")

    def _worker_loop(self, queue_name: str, worker_id: str) -> None:
        while not self._stop.is_set():
            try:
                self.engine.record_worker_heartbeat(worker_id, queue_name, "idle", "")
                task = self.engine.claim_next_task(queue_name, worker_id)
                if task:
                    self.execute_one_task(task, worker_id)
                else:
                    self._stop.wait(self.poll_interval_sec)
            except Exception as exc:
                logger.warning("Worker %s error: %s", worker_id, exc)
                self._stop.wait(1.0)

    def _healer_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.engine.self_heal_cycle()
            except Exception as exc:
                logger.warning("Self-healer cycle error: %s", exc)
            self._stop.wait(5.0)

    def start(self, queue_workers: dict[str, int] | None = None) -> None:
        alloc = queue_workers or {"research": 2, "ai_generation": 2, "rendering": 1, "publishing": 1, "general": 2}
        self._stop.clear()
        healer = threading.Thread(target=self._healer_loop, name="self-healer", daemon=True)
        healer.start()
        self._threads.append(healer)
        for qname, count in alloc.items():
            for i in range(max(1, int(count))):
                wid = f"worker-{qname}-{i + 1}"
                t = threading.Thread(target=self._worker_loop, args=(qname, wid), name=wid, daemon=True)
                t.start()
                self._threads.append(t)

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=timeout)
        self._threads.clear()
