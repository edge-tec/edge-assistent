"""Persistent SQLite Smart Reminders Store for Edge Assistant Pro."""

from __future__ import annotations

import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator


def normalize_due_at(raw_due: str) -> str:
    """Normalize a user/AI date-time string into 'YYYY-MM-DD HH:MM' local format."""
    text = (raw_due or "").strip().replace("T", " ")
    if not text:
        return (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")

    for fmt in (
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%d-%m-%Y %H:%M",
        "%H:%M",
    ):
        try:
            dt = datetime.strptime(text[:19], fmt)
            if fmt == "%H:%M":
                now = datetime.now()
                dt = now.replace(hour=dt.hour, minute=dt.minute, second=0, microsecond=0)
            elif fmt == "%Y-%m-%d":
                dt = dt.replace(hour=9, minute=0, second=0, microsecond=0)
            return dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue

    return (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")


class ReminderStore:
    """Stores smart reminders and proactive alert state inside video_brain.db."""

    def __init__(self, db_path: Path | str = "database/video_brain.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS assistant_reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'work',
                    priority TEXT NOT NULL DEFAULT 'normal',
                    status TEXT NOT NULL DEFAULT 'pending',
                    notified INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )
            conn.execute("""CREATE TABLE IF NOT EXISTS reminder_speech(
                reminder_id INTEGER PRIMARY KEY, claim TEXT NOT NULL, expires REAL NOT NULL)""")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_reminders_status_due ON assistant_reminders(status, due_at);"
            )

    def add_reminder(
        self,
        title: str,
        due_at: str = "",
        category: str = "work",
        priority: str = "normal",
    ) -> dict[str, Any]:
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Reminder title is required.")
        clean_due = normalize_due_at(due_at)
        clean_cat = (category or "work").strip().lower()
        clean_prio = (priority or "normal").strip().lower()
        if clean_prio not in ("high", "normal", "low"):
            clean_prio = "normal"

        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO assistant_reminders (title, due_at, category, priority, status, notified)
                VALUES (?, ?, ?, ?, 'pending', 0)
                """,
                (clean_title, clean_due, clean_cat, clean_prio),
            )
            row = conn.execute("SELECT * FROM assistant_reminders WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row) if row else {
                "id": cur.lastrowid,
                "title": clean_title,
                "due_at": clean_due,
                "category": clean_cat,
                "priority": clean_prio,
                "status": "pending",
                "notified": 0,
            }

    def list_reminders(self, status: str = "pending", limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status == "all":
                rows = conn.execute(
                    "SELECT * FROM assistant_reminders ORDER BY CASE WHEN status='pending' THEN 0 ELSE 1 END, due_at ASC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM assistant_reminders WHERE status = ? ORDER BY due_at ASC LIMIT ?",
                    (status, limit),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_due_unnotified(self, now_iso: str | None = None) -> list[dict[str, Any]]:
        now_str = now_iso or datetime.now().strftime("%Y-%m-%d %H:%M")
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM assistant_reminders
                WHERE status = 'pending' AND notified = 0 AND due_at <= ?
                ORDER BY priority='high' DESC, due_at ASC, id
                """,
                (now_str,),
            ).fetchall()
            return [dict(r) for r in rows]

    @contextmanager
    def spoken_alert(self, reminder_id):
        """Reserve the utterance across tabs without holding SQLite during TTS."""
        token=uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM reminder_speech WHERE expires<=?",(time.time(),))
            acquired=conn.execute("""INSERT OR IGNORE INTO reminder_speech
                SELECT id,?,? FROM assistant_reminders
                WHERE id=? AND notified=0 AND status='pending'""",
                (token,time.time()+90,reminder_id)).rowcount
        if not acquired:
            yield None
            return
        try:
            yield token
        finally:
            with self.connect() as conn:
                conn.execute("DELETE FROM reminder_speech WHERE reminder_id=? AND claim=?",(reminder_id,token))

    def mark_notified(self, reminder_id: int, token: str) -> bool:
        with self.connect() as conn:
            return conn.execute("""UPDATE assistant_reminders SET notified=1
                WHERE id=? AND status='pending' AND notified=0 AND EXISTS
                (SELECT 1 FROM reminder_speech WHERE reminder_id=? AND claim=?)""",
                (reminder_id,reminder_id,token)).rowcount==1

    @staticmethod
    def _retire_alert(conn,reminder_id):
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='proactive_alerts'").fetchone():
            conn.execute("""UPDATE proactive_alerts SET acknowledged=1
                WHERE alert_type='reminder' AND alert_key LIKE ?""",(f"rem:{int(reminder_id)}:%",))

    def mark_done(self, reminder_id: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE assistant_reminders SET status = 'done', notified = 1 WHERE id = ?",
                (int(reminder_id),),
            )
            self._retire_alert(conn,reminder_id)

    def delete_reminder(self, reminder_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM assistant_reminders WHERE id = ?", (int(reminder_id),))
            self._retire_alert(conn,reminder_id)

    def render_for_prompt(self, limit: int = 12) -> str:
        """Format pending reminders for live injection into Edge Assistant prompts."""
        pending = self.list_reminders(status="pending", limit=limit)
        if not pending:
            return "None"
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        parts: list[str] = []
        for r in pending:
            tag = "OVERDUE" if r["due_at"] <= now_str else "UPCOMING"
            parts.append(f"#{r['id']} [{tag} | {r['due_at']} | {r['category']}] {r['title']}")
        return "; ".join(parts)
