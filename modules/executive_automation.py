"""Full Executive Automation Engine: Client Bookings (.ics), Branded PDF Invoices/Quotations, Email/SMTP, and Multi-Step Campaigns."""

from __future__ import annotations

import logging
import os
import re
import smtplib
import sqlite3
import textwrap
from contextlib import contextmanager
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Iterator

from PIL import Image, ImageDraw

from config.settings import Settings
from modules.executive_actions import ExecutiveActionEngine
from modules.memory_store import AssistantMemoryStore
from modules.reminders_store import ReminderStore
from modules import weekly_report
from modules.weekly_report import _load_font

logger = logging.getLogger("modules.executive_automation")


def _safe_slug(value: str, fallback: str = "doc") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (value or "").strip()).strip("_").lower()
    return (cleaned[:36] or fallback)


class ExecutiveAutomationEngine:
    """Executes real business tasks: client shoot bookings, PDF invoices/quotations, email drafts/SMTP, and campaigns."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        weekly_report.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        self.memory = AssistantMemoryStore(self.db_path)
        self.reminders = ReminderStore(self.db_path)
        self.exec_actions = ExecutiveActionEngine(settings=self.settings)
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
                CREATE TABLE IF NOT EXISTS client_bookings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_name TEXT NOT NULL,
                    phone TEXT NOT NULL DEFAULT '',
                    service_type TEXT NOT NULL,
                    event_datetime TEXT NOT NULL,
                    location TEXT NOT NULL DEFAULT '',
                    package_amount REAL NOT NULL DEFAULT 0.0,
                    advance_paid REAL NOT NULL DEFAULT 0.0,
                    due_amount REAL NOT NULL DEFAULT 0.0,
                    status TEXT NOT NULL DEFAULT 'confirmed',
                    notes TEXT NOT NULL DEFAULT '',
                    ics_filename TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )

    def _studio_profile(self) -> dict[str, str]:
        """Extract saved studio name/phone/address from long-term memory if present."""
        facts = self.memory.list_facts(limit=40)
        profile = {
            "name": "Edge Creative & Photo Studio",
            "phone": "",
            "address": "Dhaka, Bangladesh",
        }
        for row in facts:
            if row.get("category")=="personal":
                continue
            key = str(row.get("fact_key", "")).lower()
            val = str(row.get("fact_value", "")).strip()
            if not val:
                continue
            if any(k in key for k in ("studio_name", "business_name", "স্টুডিওর নাম", "name")) and len(val) <= 80:
                profile["name"] = val
            elif any(k in key for k in ("phone", "mobile", "whatsapp", "ফোন", "নাম্বার")):
                profile["phone"] = val
            elif any(k in key for k in ("address", "location", "ঠিকানা")):
                profile["address"] = val
        return profile

    # ==========================================================================
    # 1. Client Bookings & .ics Calendar Invite Export
    # ==========================================================================
    def _parse_event_dt(self, raw_dt: str) -> datetime:
        text = (raw_dt or "").strip()
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(text, fmt)
                if fmt == "%Y-%m-%d":
                    parsed = parsed.replace(hour=10, minute=0)
                return parsed
            except ValueError:
                continue
        return (datetime.now() + timedelta(days=1)).replace(hour=11, minute=0, second=0, microsecond=0)

    def _write_ics_file(
        self,
        booking_id: int,
        client_name: str,
        service_type: str,
        start_dt: datetime,
        location: str,
        notes: str,
    ) -> str:
        end_dt = start_dt + timedelta(hours=2)
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        dt_start = start_dt.strftime("%Y%m%dT%H%M%S")
        dt_end = end_dt.strftime("%Y%m%dT%H%M%S")
        fname = f"booking_{booking_id}_{_safe_slug(client_name, 'client')}.ics"
        summary = f"{service_type} — {client_name}".replace("\n", " ")
        desc = (notes or f"Client booking for {client_name}").replace("\n", "\\n")
        loc = (location or "Photo Studio").replace("\n", " ")
        ics = "\r\n".join(
            [
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "PRODID:-//Edge Assistant//Client Booking//EN",
                "BEGIN:VEVENT",
                f"UID:edge-booking-{booking_id}@local",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{dt_start}",
                f"DTEND:{dt_end}",
                f"SUMMARY:{summary}",
                f"LOCATION:{loc}",
                f"DESCRIPTION:{desc}",
                "END:VEVENT",
                "END:VCALENDAR",
                "",
            ]
        )
        weekly_report.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        (weekly_report.REPORTS_DIR / fname).write_text(ics, encoding="utf-8")
        return fname

    def book_client_appointment(
        self,
        client_name: str,
        service_type: str,
        event_datetime: str,
        phone: str = "",
        package_amount: float = 0.0,
        advance_paid: float = 0.0,
        location: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        """Book a client shoot/meeting in SQLite, generate an .ics invite, and schedule a 2h reminder."""
        cname = (client_name or "").strip()
        stype = (service_type or "").strip()
        if not cname or not stype:
            raise ValueError("client_name and service_type are required.")
        start_dt = self._parse_event_dt(event_datetime)
        pkg = max(0.0, round(float(package_amount or 0.0), 2))
        adv = max(0.0, round(float(advance_paid or 0.0), 2))
        due = max(0.0, round(pkg - adv, 2))
        iso_dt = start_dt.strftime("%Y-%m-%d %H:%M")

        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO client_bookings
                (client_name, phone, service_type, event_datetime, location, package_amount, advance_paid, due_amount, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cname, (phone or "").strip(), stype, iso_dt, (location or "").strip(), pkg, adv, due, (notes or "").strip()),
            )
            booking_id = int(cur.lastrowid)

        ics_name = self._write_ics_file(booking_id, cname, stype, start_dt, location, notes)
        with self.connect() as conn:
            conn.execute("UPDATE client_bookings SET ics_filename = ? WHERE id = ?", (ics_name, booking_id))
            row = conn.execute("SELECT * FROM client_bookings WHERE id = ?", (booking_id,)).fetchone()
            booking = dict(row)

        rem_dt = (start_dt - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
        reminder = self.reminders.add_reminder(
            title=f"ক্লায়েন্ট বুকিং: {cname} — {stype} ({iso_dt})",
            due_at=rem_dt,
            category="client",
            priority="high",
        )
        booking["calendar_download_url"] = f"/reports/download/{ics_name}"
        booking["reminder_id"] = reminder.get("id")
        return booking

    def list_client_bookings(self, limit: int = 20, status: str = "confirmed") -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM client_bookings WHERE status = ? ORDER BY event_datetime ASC LIMIT ?",
                    (status, max(1, min(100, int(limit)))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM client_bookings ORDER BY event_datetime DESC LIMIT ?",
                    (max(1, min(100, int(limit))),),
                ).fetchall()
            return [dict(r) for r in rows]

    def render_bookings_for_prompt(self, limit: int = 5) -> str:
        rows = self.list_client_bookings(limit=limit, status="confirmed")
        if not rows:
            return "None"
        parts = []
        for r in rows:
            due = float(r.get("due_amount") or 0)
            due_txt = f", due BDT {due:,.0f}" if due > 0 else ""
            parts.append(f"#{r['id']} {r['client_name']} ({r['service_type']} @ {r['event_datetime']}{due_txt})")
        return "; ".join(parts)

    # ==========================================================================
    # 2. Branded Studio PDF Quotation / Invoice Generator
    # ==========================================================================
    def generate_pdf_document(
        self,
        doc_type: str,
        client_name: str,
        items_summary: str,
        total_amount_bdt: float,
        advance_paid_bdt: float = 0.0,
        client_phone: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        """Generate a clean branded PDF Invoice or Quotation saved in output/reports/ and indexed in deliverables."""
        kind = (doc_type or "quotation").strip().lower()
        if kind not in ("invoice", "quotation"):
            kind = "quotation"
        cname = (client_name or "Valued Client").strip()
        total = max(0.0, round(float(total_amount_bdt or 0.0), 2))
        advance = max(0.0, round(float(advance_paid_bdt or 0.0), 2))
        due = max(0.0, round(total - advance, 2))
        profile = self._studio_profile()
        now = datetime.now()
        doc_no = f"{'INV' if kind == 'invoice' else 'QUO'}-{now.strftime('%Y%m%d-%H%M%S')}"
        filename = f"{kind}_{now.strftime('%Y%m%d_%H%M%S')}_{_safe_slug(cname, 'client')}.pdf"
        weekly_report.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        pdf_path = weekly_report.REPORTS_DIR / filename

        # A4 portrait canvas at 150 DPI (1240 x 1754)
        img = Image.new("RGB", (1240, 1754), (249, 250, 252))
        draw = ImageDraw.Draw(img)

        f_brand = _load_font(42, bold=True)
        f_title = _load_font(34, bold=True)
        f_h2 = _load_font(26, bold=True)
        f_body = _load_font(22, bold=False)
        f_small = _load_font(19, bold=False)

        # Header banner
        draw.rectangle([(0, 0), (1240, 240)], fill=(18, 25, 38))
        draw.text((70, 52), profile["name"][:48], fill=(255, 255, 255), font=f_brand)
        sub_line = " | ".join(x for x in (profile["address"], profile["phone"]) if x)
        draw.text((70, 118), sub_line[:75], fill=(168, 199, 250), font=f_small)
        badge = "INVOICE" if kind == "invoice" else "QUOTATION"
        draw.rounded_rectangle([(930, 58), (1170, 130)], radius=14, fill=(66, 133, 244))
        draw.text((965, 76), badge, fill=(255, 255, 255), font=f_title)
        draw.text((930, 150), f"No: {doc_no}", fill=(220, 230, 245), font=f_small)
        draw.text((930, 182), f"Date: {now.strftime('%d %b %Y')}", fill=(180, 195, 215), font=f_small)

        # Client box
        y = 285
        draw.rounded_rectangle([(70, y), (1170, y + 135)], radius=14, fill=(255, 255, 255), outline=(220, 226, 235), width=2)
        draw.text((100, y + 22), "PREPARED FOR:", fill=(100, 116, 139), font=f_small)
        draw.text((100, y + 54), cname[:60], fill=(15, 23, 42), font=f_h2)
        if client_phone:
            draw.text((100, y + 94), f"Phone / WhatsApp: {client_phone.strip()}", fill=(71, 85, 105), font=f_small)

        # Service & Package Details
        y = 460
        draw.text((70, y), "SERVICE & DELIVERABLES", fill=(30, 41, 59), font=f_h2)
        y += 46
        draw.rounded_rectangle([(70, y), (1170, y + 480)], radius=14, fill=(255, 255, 255), outline=(220, 226, 235), width=2)
        raw_lines = [ln.strip() for ln in re.split(r"[\n,;]+", items_summary or "Professional Studio Service") if ln.strip()]
        cy = y + 32
        for idx, line in enumerate(raw_lines[:12], start=1):
            wrapped = textwrap.wrap(f"{idx}. {line}", width=66)
            for wline in wrapped:
                if cy > y + 430:
                    break
                draw.text((100, cy), wline, fill=(30, 41, 59), font=f_body)
                cy += 36

        # Totals summary card
        y = 985
        draw.rounded_rectangle([(620, y), (1170, y + 250)], radius=14, fill=(241, 245, 249), outline=(203, 213, 225), width=2)
        draw.text((655, y + 28), "Total Package Amount:", fill=(51, 65, 85), font=f_body)
        draw.text((945, y + 28), f"BDT {total:,.0f}", fill=(15, 23, 42), font=f_h2)
        draw.text((655, y + 88), "Advance Paid:", fill=(51, 65, 85), font=f_body)
        draw.text((945, y + 88), f"BDT {advance:,.0f}", fill=(22, 163, 74), font=f_h2)
        draw.line([(650, y + 148), (1140, y + 148)], fill=(148, 163, 184), width=2)
        draw.text((655, y + 172), "Balance Due:", fill=(15, 23, 42), font=f_h2)
        draw.text((945, y + 172), f"BDT {due:,.0f}", fill=(220, 38, 38) if due > 0 else (22, 163, 74), font=f_title)

        # Notes & Footer
        if notes:
            draw.text((70, 1005), "NOTES / TERMS:", fill=(71, 85, 105), font=f_small)
            ny = 1042
            for wline in textwrap.wrap(notes.strip(), width=38)[:6]:
                draw.text((70, ny), wline, fill=(71, 85, 105), font=f_small)
                ny += 30

        draw.line([(70, 1560), (420, 1560)], fill=(148, 163, 184), width=2)
        draw.text((70, 1575), "Authorized Signature", fill=(71, 85, 105), font=f_small)
        draw.text((70, 1665), "Generated by Edge Assistant Executive Studio Suite", fill=(148, 163, 184), font=f_small)

        img.save(str(pdf_path), "PDF", resolution=150.0)

        summary_text = (
            f"{badge} #{doc_no}\nClient: {cname}\nItems: {items_summary}\n"
            f"Total: BDT {total:,.0f} | Advance: BDT {advance:,.0f} | Due: BDT {due:,.0f}\n"
            f"PDF: /reports/download/{filename}"
        )
        saved = self.exec_actions._save_deliverable(
            action_type=f"pdf_{kind}",
            title=f"{badge}: {cname} (BDT {total:,.0f})",
            content=summary_text,
            status="draft",
            external_url=f"/reports/download/{filename}",
        )
        return {
            "status": "generated",
            "doc_no": doc_no,
            "doc_type": kind,
            "client_name": cname,
            "total_bdt": total,
            "advance_bdt": advance,
            "due_bdt": due,
            "filename": filename,
            "pdf_path": str(pdf_path),
            "download_url": f"/reports/download/{filename}",
            "deliverable_id": saved.get("id"),
        }

    # ==========================================================================
    # 3. Email Draft & SMTP Dispatch
    # ==========================================================================
    def draft_email(self, recipient_email: str, subject: str, topic_or_points: str) -> dict[str, Any]:
        """Draft a polished executive email and persist it in executive_deliverables."""
        prompt = (
            "Write a clear, polished, professional email based on the details below. "
            "Use natural Bangladeshi Bangla unless the subject/points clearly request English.\n"
            f"Recipient: {recipient_email}\n"
            f"Subject: {subject}\n"
            f"Key Points: {topic_or_points}\n\n"
            "Output ONLY the email body ready to send (greeting, clear message, sign-off; no markdown fences)."
        )
        body = self.exec_actions._generate_bangla_copy(prompt)
        return self.exec_actions._save_deliverable(
            action_type="email_draft",
            title=f"Email to {recipient_email}: {subject[:50]}",
            content=f"To: {recipient_email}\nSubject: {subject}\n\n{body}",
            status="draft",
        )

    def send_email_smtp(self, recipient_email: str, subject: str, body: str) -> dict[str, Any]:
        """Send an approved email over SMTP using SMTP_HOST/PORT/USER/PASSWORD from .env."""
        if self.settings.dry_run:
            return {"status": "dry_run", "message": "DRY_RUN enabled. Email was not sent."}
        host = os.getenv("SMTP_HOST", "").strip()
        port = int(os.getenv("SMTP_PORT", "587").strip() or "587")
        user = os.getenv("SMTP_USER", "").strip()
        password = os.getenv("SMTP_PASSWORD", "").strip()
        sender = os.getenv("SMTP_FROM", user).strip()
        if not host or not user or not password:
            return {
                "status": "missing_credentials",
                "message": "SMTP_HOST, SMTP_USER, এবং SMTP_PASSWORD .env ফাইলে সেট করা নেই।",
            }
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = recipient_email
        msg.set_content(body)
        from modules.integration_status import smtp_connection
        with smtp_connection(host, port, user, password) as smtp:
            smtp.send_message(msg)
        return {"status": "sent", "to": recipient_email, "subject": subject}

    # ==========================================================================
    # 4. Connected Platform Readiness Inspector (No Secret Exposure)
    # ==========================================================================
    def check_connected_platforms(self, live: bool = False) -> dict[str, Any]:
        """Report verified connections separately from configured credentials."""
        from modules.integration_status import integration_status
        return integration_status(self.settings, live=live)
