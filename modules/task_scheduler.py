"""Persistent Recurring, Interval & CRON Task Scheduler with Missed-Schedule Recovery & Duplicate Occurrence Protection."""

from __future__ import annotations

import calendar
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
            step = int(part[2:])
            if step < 1:
                raise ValueError("CRON step must be positive")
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
    base = datetime.fromtimestamp(after_ts)
    kind = schedule_type.strip().lower()
    spec = spec.strip()
    if kind == "once":
        return datetime.fromisoformat(spec.replace("Z", "+00:00")).timestamp()
    if kind == "interval":
        minutes = int(spec)
        if not 1 <= minutes <= 525600:
            raise ValueError("Interval must be 1–525600 minutes")
        return after_ts + minutes * 60
    if kind in ("daily", "weekly", "monthly"):
        parts = spec.split()
        if not parts or len(parts) > (1 if kind == "daily" else 2):
            raise ValueError("Use HH:MM, weekly 1–7 HH:MM or monthly 1–31 HH:MM")
        clock = datetime.strptime(parts[-1], "%H:%M")
        candidate = base.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
        if kind == "weekly":
            day = int(parts[0]) if len(parts)==2 else base.isoweekday()
            if not 1 <= day <= 7:
                raise ValueError("Weekday must be 1–7 (Monday–Sunday)")
            candidate += timedelta(days=(day-base.isoweekday())%7)
            if candidate <= base:
                candidate += timedelta(days=7)
        elif kind == "monthly":
            day = int(parts[0]) if len(parts)==2 else base.day
            if not 1 <= day <= 31:
                raise ValueError("Day must be 1–31")
            candidate = candidate.replace(day=min(day, calendar.monthrange(base.year,base.month)[1]))
            if candidate <= base:
                candidate = candidate.replace(day=1) + timedelta(days=32)
                candidate = candidate.replace(day=min(day, calendar.monthrange(candidate.year,candidate.month)[1]))
        elif candidate <= base:
            candidate += timedelta(days=1)
        return candidate.timestamp()
    if kind == "cron" and len(spec.split()) == 5:
        minute, hour, *_ = spec.split()
        hours = [h for h in range(24) if _cron_field_matches(hour,h)]
        minutes = [m for m in range(60) if _cron_field_matches(minute,m)]
        if not hours or not minutes:
            raise ValueError("Invalid CRON time")
        for offset in range(366*8):
            day = (base + timedelta(days=offset)).replace(second=0,microsecond=0)
            if not cron_matches(spec,day.replace(hour=hours[0],minute=minutes[0])):
                continue
            for h in hours:
                for m in minutes:
                    probe = day.replace(hour=h,minute=m)
                    if probe > base:
                        return probe.timestamp()
    raise ValueError("Invalid schedule type or expression")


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
        schedule_type = schedule_type.strip().lower()
        schedule_spec = schedule_spec.strip()
        if not name.strip() or not instructions.strip() or missed_policy not in ("run_once","skip"):
            raise ValueError("Name, instructions and a valid missed policy are required")
        if schedule_type in ("weekly","monthly") and len(schedule_spec.split())==1:
            today = datetime.fromtimestamp(now)
            day = today.isoweekday() if schedule_type=="weekly" else today.day
            schedule_spec = f"{day} {schedule_spec}"
        due = compute_next_run(schedule_type, schedule_spec, now)
        if next_run_at is not None:
            due = float(next_run_at)
        if task_type.strip() == "facebook_automation":
            config = dict(config or {}, dry_at_accept=bool(self.settings.dry_run), page_at_accept=self.settings.fb_page_id)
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

        for candidate in due_rows:
            sid = candidate["schedule_id"]
            with self.connect() as conn:
                # Claim, enqueue and advance as one transaction across worker processes.
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("""SELECT * FROM task_schedules WHERE schedule_id=?
                    AND enabled=1 AND next_run_at=? AND next_run_at<=?""",
                    (sid, candidate["next_run_at"], now)).fetchone()
                if not row or conn.execute("SELECT emergency_stop FROM emergency_control WHERE id=1").fetchone()[0]:
                    continue
                due = row["next_run_at"]
                once = row["schedule_type"] == "once"
                try:
                    nxt = 0 if once else compute_next_run(row["schedule_type"],row["schedule_spec"],now)
                    cfg = json.loads(row["config_json"])
                    if not isinstance(cfg,dict) or not row["instructions"].strip():
                        raise ValueError("Invalid task configuration")
                except (ValueError, TypeError, OverflowError):
                    logger.warning("Disabled invalid schedule %s", sid)
                    conn.execute("UPDATE task_schedules SET enabled=0 WHERE schedule_id=?", (sid,))
                    continue
                conn.execute("""UPDATE task_schedules SET next_run_at=?, enabled=?,
                    updated_at=datetime('now','localtime') WHERE schedule_id=?""",(nxt,int(not once),sid))
                if now-due > 120 and row["missed_policy"] == "skip":
                    continue
                cfg["parent_schedule_id"] = sid
                if row["task_type"] == "facebook_automation":
                    cfg["dry_at_accept"] = cfg.get("dry_at_accept",True) or self.settings.dry_run
                key = f"sched:{sid}:{int(due // 60)}"
                task = self.task_engine._insert_task(conn,row["task_type"],row["instructions"],
                    row["queue_name"],cfg,row["priority"],None,key)
                recorded = conn.execute("""INSERT OR IGNORE INTO schedule_runs
                    (schedule_id,occurrence_key,task_id) VALUES (?,?,?)""",(sid,key,task["task_id"]))
                if recorded.rowcount:
                    conn.execute("UPDATE task_schedules SET last_run_at=?, run_count=run_count+1 WHERE schedule_id=?",
                                 (now,sid))
                    dispatched.append({"schedule_id":sid,"task_id":task["task_id"],
                                       "deduplicated":task["deduplicated"]})
        return dispatched
