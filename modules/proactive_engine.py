"""Proactive Assistant Engine: Auto-detects overdue reminders, upcoming shoots, job failures, and daily morning briefings."""

from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

import requests

from config.settings import Settings
from modules.executive_automation import ExecutiveAutomationEngine
from modules.operations import Ops
from modules.daily_assistant import daily_summary
from modules.reminders_store import ReminderStore
from modules.weekly_report import WeeklyReportEngine

logger = logging.getLogger("modules.proactive_engine")


class ProactiveEngine:
    """Runs periodically inside worker.py (and on-demand) to surface proactive alerts & daily briefings."""

    def __init__(self, settings: Settings | None = None, db_path: Path | str | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(db_path) if db_path is not None else Path(self.settings.db_path)
        if db_path is not None:
            self.settings = replace(self.settings, db_path=self.db_path)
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
                CREATE TABLE IF NOT EXISTS proactive_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_key TEXT NOT NULL UNIQUE,
                    alert_type TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT 'info',
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    acknowledged INTEGER NOT NULL DEFAULT 0,
                    dispatched_telegram INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )

    def _send_telegram_note(self, title: str, message: str) -> bool:
        if self.settings.dry_run:
            return False
        token = (self.settings.telegram_bot_token or "").strip()
        chat_id = (self.settings.telegram_chat_id or "").strip()
        if not token or not chat_id:
            return False
        try:
            resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": f"🔔 {title}\n\n{message}"},
                timeout=8,
            )
            return bool(resp.ok)
        except Exception as exc:
            logger.warning("Proactive Telegram dispatch skipped: %s", type(exc).__name__)
            return False

    def create_alert(
        self,
        alert_key: str,
        alert_type: str,
        title: str,
        message: str,
        severity: str = "info",
        notify_telegram: bool = True,
    ) -> dict[str, Any] | None:
        """Create a deduplicated proactive alert (returns None if alert_key already exists)."""
        with self.connect() as conn:
            cur = conn.execute(
                """INSERT INTO proactive_alerts (alert_key, alert_type, severity, title, message)
                   VALUES (?, ?, ?, ?, ?) ON CONFLICT(alert_key) DO NOTHING""",
                (alert_key, alert_type, severity, title.strip(), message.strip()),
            )
            if not cur.rowcount:
                return None
            alert_id = cur.lastrowid
        # Commit the claim before contacting Telegram, without holding a write lock.
        sent = notify_telegram and self._send_telegram_note(title, message)
        with self.connect() as conn:
            if sent:
                conn.execute("UPDATE proactive_alerts SET dispatched_telegram=1 WHERE id=?", (alert_id,))
            row = conn.execute("SELECT * FROM proactive_alerts WHERE id = ?", (alert_id,)).fetchone()
            return dict(row) if row else None

    def list_alerts(self, include_acknowledged: bool = False, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if include_acknowledged:
                rows = conn.execute(
                    "SELECT * FROM proactive_alerts ORDER BY id DESC LIMIT ?",
                    (max(1, min(100, int(limit))),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM proactive_alerts WHERE acknowledged = 0 ORDER BY id DESC LIMIT ?",
                    (max(1, min(100, int(limit))),),
                ).fetchall()
            return [dict(r) for r in rows]

    def acknowledge_alert(self, alert_id: int) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE proactive_alerts SET acknowledged = 1 WHERE id = ?", (int(alert_id),))

    def run_cycle(self, now: datetime | None = None, force_briefing: bool = False) -> dict[str, Any]:
        """Inspect reminders, bookings, failed/review jobs, and morning briefing window; emit deduped alerts."""
        current = now or datetime.now()
        created: list[dict[str, Any]] = []

        # 1) Overdue or upcoming reminders (within next 30 minutes)
        rem_store = ReminderStore(self.db_path)
        for rem in rem_store.list_reminders(status="pending", limit=50):
            due_str = str(rem.get("due_at") or "").strip()
            if not due_str:
                continue
            try:
                due_dt = datetime.strptime(due_str[:16], "%Y-%m-%d %H:%M")
            except ValueError:
                continue
            if due_dt <= current + timedelta(minutes=30):
                is_overdue = due_dt < current
                alert = self.create_alert(
                    alert_key=f"rem:{rem['id']}:{due_str[:16]}",
                    alert_type="reminder",
                    severity="high" if is_overdue else "warning",
                    title="⏰ বকেয়া রিমাইন্ডার" if is_overdue else "⏰ আসন্ন রিমাইন্ডার",
                    message=f"{rem['title']} (সময়: {due_str})",
                )
                if alert:
                    created.append(alert)

        # 2) Upcoming client shoots/bookings within next 24 hours
        auto = ExecutiveAutomationEngine(self.settings)
        with auto.connect() as db:
            upcoming = db.execute("""SELECT * FROM client_bookings WHERE status='confirmed'
                AND event_datetime BETWEEN ? AND ? ORDER BY event_datetime""",
                ((current-timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"),
                 (current+timedelta(hours=24)).strftime("%Y-%m-%d %H:%M"))).fetchall()
        for row in upcoming:
            bk = dict(row)
            ev_str = str(bk.get("event_datetime") or "").strip()
            try:
                ev_dt = datetime.strptime(ev_str[:16], "%Y-%m-%d %H:%M")
            except ValueError:
                continue
            if current - timedelta(hours=1) <= ev_dt <= current + timedelta(hours=24):
                due = float(bk.get("due_amount") or 0)
                due_note = f" | বাকি টাকা: ৳{due:,.0f}" if due > 0 else " | সম্পূর্ণ পেইড"
                loc = f" | স্থান: {bk['location']}" if bk.get("location") else ""
                alert = self.create_alert(
                    alert_key=f"booking:{bk['id']}:{ev_str[:10]}",
                    alert_type="booking",
                    severity="high",
                    title=f"📸 আসন্ন ক্লায়েন্ট বুকিং: {bk['client_name']}",
                    message=f"{bk['service_type']} — {ev_str}{loc}{due_note}",
                )
                if alert:
                    created.append(alert)

        # 3) Background worker failed/review job watchdog
        ops = Ops(self.settings)
        for job in ops.jobs(limit=20):
            if job.get("status") in ("failed", "review"):
                alert = self.create_alert(
                    alert_key=f"job:{job['id']}:{job['status']}",
                    alert_type="job_watchdog",
                    severity="warning",
                    title=f"⚠️ ব্যাকগ্রাউন্ড জব #{job['id']} ({job['status']})",
                    message=f"{job.get('kind', 'job')}: {job.get('topic', '')} — {job.get('error', 'চেক করুন')}",
                )
                if alert:
                    created.append(alert)

        # 4) Once-daily Morning Executive Briefing (default >= 9 AM local)
        try:
            briefing_hour = int(os.getenv("MORNING_BRIEFING_HOUR", "9"))
            if not 0 <= briefing_hour <= 23:
                briefing_hour = 9
        except ValueError:
            briefing_hour = 9
        if force_briefing or current.hour >= briefing_hour:
            day_key = f"morning_briefing:{current.strftime('%Y-%m-%d')}"
            fin = WeeklyReportEngine(self.settings).get_period_metrics(days=7)
            with self.connect() as db:
                today = " ".join(daily_summary(db, ("finance", "bookings", "reminders"), current))
            msg = (
                f"{today} গত ৭ দিনে আয় ৳{fin['total_income']:,.0f}, খরচ ৳{fin['total_expense']:,.0f}, "
                f"নিট লাভ ৳{fin['net_profit']:,.0f}। নতুন হোয়াটসঅ্যাপ লিড {fin['new_whatsapp_leads']}টি।"
            )
            alert = self.create_alert(
                alert_key=day_key,
                alert_type="daily_briefing",
                severity="info",
                title=f"☀️ আজকের এক্সিকিউটিভ ব্রিফিং ({current.strftime('%d %b')})",
                message=msg,
            )
            if alert:
                created.append(alert)

        return {
            "checked_at": current.isoformat(timespec="seconds"),
            "new_alerts": len(created),
            "active_alerts": len(self.list_alerts(include_acknowledged=False)),
        }
