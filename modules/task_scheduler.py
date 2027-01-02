"""Persistent Recurring, Interval & CRON Task Scheduler with Missed-Schedule Recovery & Duplicate Occurrence Protection."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from config.settings import Settings
from modules.task_engine import PersistentTaskEngine

logger = logging.getLogger("modules.task_scheduler")
_SCHED_LOCK = threading.RLock()


def _cron_field_matches(expr: str, value: int) -> bool:
    expr = expr.strip()
    if expr == "*":
        return True
    for part in expr.split(","):
        part = part.strip()
        if part.startswith("*/"):
            step = max(1, int(part[2:]))
            if value % step == 0:
                return True
        elif "-" in part:
            lo, hi = part.split("-", 1)
            if int(lo) <= value <= int(hi):
                return True
        else:
            if int(part) == value:
                return True
    return False


def cron_matches(cron_expr: str, dt: datetime) -> bool:
    """Evaluate a standard 5-field CRON expression (minute hour day month weekday)."""
    parts = (cron_expr or "").split()
    if len(parts) != 5:
        return False
    minute, hour, day, month, dow = parts
    # Python weekday(): Mon=0..Sun=6; standard cron: Sun=0 or 7, Mon=1..Sat=6
    cron_dow = (dt.weekday() + 1) % 7
    try:
        return (
            _cron_field_matches(minute, dt.minute)
            and _cron_field_matches(hour, dt.hour)
            and _cron_field_matches(day, dt.day)
            and _cron_field_matches(month, dt.month)
            and (_cron_field_matches(dow, cron_dow) or (cron_dow == 0 and _cron_field_matches(dow, 7)))
        )
    except ValueError:
        return False


def compute_next_run(schedule_type: str, spec: str, after_ts: float) -> float:
    """Compute the next UNIX timestamp for once/daily/weekly/monthly/interval/cron schedules."""
    base_dt = datetime.fromtimestamp(after_ts)
    st = (schedule_type or "daily").strip().lower()
    if st == "once":
        try:
            return datetime.fromisoformat(spec.replace("Z", "+00:00")).timestamp()
        except Exception:
            return after_ts + 60.0
    if st == "interval":
        mins = max(1, int(float(spec or "60")))
        return after_ts + mins * 60.0
    if st == "daily":
        hh, mm = (int(x) for x in (spec or "09:00").split(":")[:2])
        cand = base_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cand <= base_dt:
            cand += timedelta(days=1)
        return cand.timestamp()
    if st == "weekly":
        return after_ts + 7 * 86400.0
    if st == "monthly":
        return after_ts + 30 * 86400.0
    if st == "cron":
        probe = (base_dt + timedelta(minutes=1)).replace(second=0, microsecond=0)
        for _ in range(60 * 24 * 8):  # search up to 8 days ahead
            if cron_matches(spec, probe):
                return probe.timestamp()
            probe += timedelta(minutes=1)
    return after_ts + 3600.0


class PersistentTaskScheduler:
    """Database-backed recurring & CRON scheduler executing independently of any browser session."""

    def __init__(self, settings: Settings | None = None, *, task_engine: PersistentTaskEngine | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.task_engine = task_engine or PersistentTaskEngine(self.settings)
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with _SCHED_LOCK:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode = WAL;")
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
                CREATE TABLE IF NOT EXISTS task_schedules (
                    schedule_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    schedule_type TEXT NOT NULL DEFAULT 'daily',
                    schedule_spec TEXT NOT NULL DEFAULT '09:00',
                    task_type TEXT NOT NULL DEFAULT 'video_production',
                    queue_name TEXT NOT NULL DEFAULT 'rendering',
                    instructions TEXT NOT NULL DEFAULT '',
                    config_json TEXT NOT NULL DEFAULT '{}',
                    priority INTEGER NOT NULL DEFAULT 55,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    missed_policy TEXT NOT NULL DEFAULT 'run_once',
                    next_run_at REAL NOT NULL DEFAULT 0.0,
                    last_run_at REAL NOT NULL DEFAULT 0.0,
                    run_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                CREATE TABLE IF NOT EXISTS schedule_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    schedule_id TEXT NOT NULL,
                    occurrence_key TEXT NOT NULL UNIQUE,
                    task_id TEXT NOT NULL,
                    triggered_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )

    def create_schedule(
        self,
        *,
        name: str,
        schedule_type: str,
        schedule_spec: str,
        task_type: str,
        instructions: str,
        queue_name: str = "general",
        config: dict[str, Any] | None = None,
        priority: int = 55,
        missed_policy: str = "run_once",
        next_run_at: float | None = None,
    ) -> dict[str, Any]:
        import uuid
        sid = f"SCH-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:5].upper()}"
        now = time.time()
        due = float(next_run_at) if next_run_at is not None else compute_next_run(schedule_type, schedule_spec, now)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO task_schedules (
                    schedule_id, name, schedule_type, schedule_spec, task_type, queue_name,
                    instructions, config_json, priority, enabled, missed_policy, next_run_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    sid, name.strip(), schedule_type.strip().lower(), schedule_spec.strip(),
                    task_type.strip(), queue_name.strip(), instructions.strip(),
                    json.dumps(config or {}, ensure_ascii=False), int(priority), missed_policy, due,
                ),
            )
            return dict(conn.execute("SELECT * FROM task_schedules WHERE schedule_id = ?", (sid,)).fetchone())

    def list_schedules(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        where = "WHERE enabled = 1" if enabled_only else ""
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(f"SELECT * FROM task_schedules {where} ORDER BY next_run_at ASC").fetchall()]

    def toggle_schedule(self, schedule_id: str, enabled: bool) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE task_schedules SET enabled = ?, updated_at = datetime('now','localtime') WHERE schedule_id = ?",
                (1 if enabled else 0, schedule_id),
            )

    def delete_schedule(self, schedule_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM task_schedules WHERE schedule_id = ?", (schedule_id,))

    def tick(self, now_ts: float | None = None) -> list[dict[str, Any]]:
        """Dispatch all due & missed schedules into PersistentTaskEngine (strictly idempotent per occurrence)."""
        now = float(now_ts if now_ts is not None else time.time())
        if self.task_engine.get_emergency_stop()["active"]:
            return []
        dispatched: list[dict[str, Any]] = []
        with self.connect() as conn:
            due_rows = conn.execute(
                "SELECT * FROM task_schedules WHERE enabled = 1 AND next_run_at > 0 AND next_run_at <= ?",
                (now,),
            ).fetchall()

        for row in due_rows:
            sid = row["schedule_id"]
            due_bucket = int(float(row["next_run_at"]) // 60)
            occ_key = f"sched:{sid}:{due_bucket}"
            is_missed = (now - float(row["next_run_at"])) > 120.0

            if is_missed and row["missed_policy"] == "skip":
                nxt = 0.0 if row["schedule_type"] == "once" else compute_next_run(row["schedule_type"], row["schedule_spec"], now)
                with self.connect() as conn:
                    conn.execute(
                        "UPDATE task_schedules SET next_run_at = ?, enabled = CASE WHEN schedule_type='once' THEN 0 ELSE enabled END WHERE schedule_id = ?",
                        (nxt, sid),
                    )
                continue

            cfg = json.loads(row["config_json"] or "{}")
            cfg["parent_schedule_id"] = sid
            task = self.task_engine.create_task(
                task_type=row["task_type"],
                instructions=row["instructions"],
                queue_name=row["queue_name"],
                config=cfg,
                priority=int(row["priority"]),
                idempotency_key=occ_key,
            )
            nxt = 0.0 if row["schedule_type"] == "once" else compute_next_run(row["schedule_type"], row["schedule_spec"], now)
            with self.connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO schedule_runs (schedule_id, occurrence_key, task_id) VALUES (?, ?, ?)",
                    (sid, occ_key, task["task_id"]),
                )
                conn.execute(
                    """
                    UPDATE task_schedules
                    SET last_run_at = ?, next_run_at = ?, run_count = run_count + 1,
                        enabled = CASE WHEN schedule_type='once' THEN 0 ELSE enabled END,
                        updated_at = datetime('now', 'localtime')
                    WHERE schedule_id = ?
                    """,
                    (now, nxt, sid),
                )
            dispatched.append({"schedule_id": sid, "task_id": task["task_id"], "deduplicated": task.get("deduplicated", False)})
        return dispatched
