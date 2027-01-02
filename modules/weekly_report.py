"""Weekly Income, Expense & Growth Executive Report Engine (PDF + Bangla Voice Note + Telegram Dispatch)."""

from __future__ import annotations

import logging
import math
import sqlite3
import textwrap
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

import requests
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel

from config.settings import Settings
from modules.gemini_client import GeminiBrain

logger = logging.getLogger("modules.weekly_report")

REPORTS_DIR = Path("output/reports")


class WeeklyBriefingAI(BaseModel):
    headline: str
    bangla_executive_summary: str
    top_3_next_week_actions: list[str]
    voice_script_bangla: str


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a crisp Unicode/Bangla-capable TrueType font on macOS or Ubuntu Linux."""
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/KohinoorBangla.ttc",
        "/System/Library/Fonts/Supplemental/Bangla Sangam MN.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansBengali-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ]
    for path in candidates:
        p = Path(path)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


class WeeklyReportEngine:
    """Manages business income/expense ledger and builds combined Weekly Executive PDF + Voice + Telegram reports."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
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
                CREATE TABLE IF NOT EXISTS business_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entry_type TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'photo_studio',
                    amount REAL NOT NULL DEFAULT 0.0,
                    note TEXT NOT NULL DEFAULT '',
                    entry_date TEXT NOT NULL DEFAULT (date('now', 'localtime')),
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )

    # ------------------------------------------------------------------
    # Business Income / Expense Ledger CRUD
    # ------------------------------------------------------------------
    def add_entry(
        self,
        entry_type: str,
        category: str,
        amount: float,
        note: str = "",
        entry_date: str = "",
    ) -> dict[str, Any]:
        etype = (entry_type or "").strip().lower()
        if etype not in ("expense", "income"):
            raise ValueError("Expected income or expense.")
        cat = (category or "photo_studio").strip().lower()
        amt = round(float(amount), 2)
        if not math.isfinite(amt) or amt <= 0:
            raise ValueError("Amount must be greater than 0.")
        edate = (entry_date or "").strip() or datetime.now().strftime("%Y-%m-%d")

        edate = datetime.strptime(edate, "%Y-%m-%d").date().isoformat()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO business_ledger (entry_type, category, amount, note, entry_date)
                VALUES (?, ?, ?, ?, ?)
                """,
                (etype, cat, amt, (note or "").strip(), edate),
            )
            row = conn.execute("SELECT * FROM business_ledger WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row) if row else {}

    def list_entries(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM business_ledger ORDER BY entry_date DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_entry(self, entry_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM business_ledger WHERE id = ?", (int(entry_id),))

    def get_period_metrics(self, days: int = 7) -> dict[str, Any]:
        """Aggregate last N days of finance, video analytics, AI learnings, and WhatsApp leads."""
        if not 1 <= days <= 3650:
            raise ValueError("Choose between 1 and 3650 days.")
        today = datetime.now().date()
        cutoff_date = (today - timedelta(days=days - 1)).isoformat()
        period = (cutoff_date, (today + timedelta(days=1)).isoformat())

        with self.connect() as conn:
            ledger_rows = conn.execute(
                "SELECT * FROM business_ledger WHERE entry_date >= ? AND entry_date < ? ORDER BY entry_date DESC",
                period,
            ).fetchall()
            income = sum(float(r["amount"]) for r in ledger_rows if r["entry_type"] == "income")
            expense = sum(float(r["amount"]) for r in ledger_rows if r["entry_type"] == "expense")
            net_profit = round(income - expense, 2)
            margin_pct = round((net_profit / income) * 100, 1) if income > 0 else 0.0

            cat_totals: dict[str, dict[str, float]] = {}
            for r in ledger_rows:
                c = r["category"]
                cat_totals.setdefault(c, {"income": 0.0, "expense": 0.0})
                cat_totals[c][r["entry_type"]] += float(r["amount"])

            # Video & Analytics metrics
            def _safe_scalar(sql: str, params: tuple[Any, ...] = ()) -> Any:
                try:
                    row = conn.execute(sql, params).fetchone()
                    return row[0] if row and row[0] is not None else 0
                except Exception:
                    return 0

            videos_count = int(_safe_scalar(
                "SELECT COUNT(*) FROM videos WHERE platform != 'local' AND "
                "published_at >= datetime(?, 'utc') AND published_at < datetime(?, 'utc')", period))
            # Each sync records another snapshot of the same platform counters.
            total_views = total_comments = 0
            avg_ret = 0.0
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='analytics_snapshots'").fetchone():
                row = conn.execute("""
                    WITH ranked AS (
                        SELECT views, comments, retention_percent,
                               ROW_NUMBER() OVER (PARTITION BY video_id ORDER BY recorded_at DESC, id DESC) AS seq
                        FROM analytics_snapshots
                        WHERE recorded_at >= datetime(?, 'utc') AND recorded_at < datetime(?, 'utc')
                    )
                    SELECT SUM(views), SUM(comments), AVG(retention_percent) FROM ranked WHERE seq=1
                """, period).fetchone()
                total_views, total_comments, avg_ret = int(row[0] or 0), int(row[1] or 0), round(row[2] or 0, 1)
            new_leads = int(_safe_scalar("SELECT COUNT(*) FROM whatsapp_leads WHERE created_at >= ? AND created_at < ?", period))
            active_rules = int(_safe_scalar("SELECT COUNT(*) FROM ai_learnings WHERE is_active = 1"))

        return {
            "days": days,
            "period_start": cutoff_date,
            "period_end": today.isoformat(),
            "total_income": round(income, 2),
            "total_expense": round(expense, 2),
            "net_profit": net_profit,
            "profit_margin_pct": margin_pct,
            "category_breakdown": cat_totals,
            "ledger_count": len(ledger_rows),
            "videos_published": videos_count,
            "total_views": total_views,
            "avg_retention_pct": avg_ret,
            "total_comments": total_comments,
            "new_whatsapp_leads": new_leads,
            "active_ai_rules": active_rules,
        }

    # ------------------------------------------------------------------
    # Executive PDF Renderer (A4 150 DPI via Pillow — Zero Extra Deps)
    # ------------------------------------------------------------------
    def _render_executive_pdf(self, metrics: dict[str, Any], ai_summary: dict[str, Any], pdf_path: Path) -> Path:
        w, h = 1240, 1754  # A4 @ 150 DPI
        img = Image.new("RGB", (w, h), (18, 20, 28))
        draw = ImageDraw.Draw(img)

        f_title = _load_font(40, bold=True)
        f_h2 = _load_font(26, bold=True)
        f_kpi = _load_font(32, bold=True)
        f_body = _load_font(21)
        f_small = _load_font(17)

        # Header Banner
        draw.rounded_rectangle([(48, 44), (w - 48, 195)], radius=24, fill=(30, 39, 64), outline=(66, 133, 244), width=2)
        draw.text((80, 72), "EDGE ASSISTANT — WEEKLY EXECUTIVE REPORT", fill=(138, 180, 248), font=f_title)
        draw.text(
            (80, 134),
            f"Period: {metrics['period_start']} to {metrics['period_end']}  |  Niche: {self.settings.channel_niche}",
            fill=(200, 208, 224),
            font=f_small,
        )

        # 4 Financial KPI Cards
        y = 228
        cards = [
            ("TOTAL INCOME", f"BDT {metrics['total_income']:,.0f}", (34, 68, 48), (129, 201, 149)),
            ("TOTAL EXPENSE", f"BDT {metrics['total_expense']:,.0f}", (72, 36, 40), (242, 139, 130)),
            ("NET PROFIT", f"BDT {metrics['net_profit']:,.0f}", (32, 54, 88), (138, 180, 248)),
            ("PROFIT MARGIN", f"{metrics['profit_margin_pct']}%", (58, 40, 82), (197, 138, 249)),
        ]
        card_w = (w - 96 - 48) // 4
        for idx, (label, val, bg, fg) in enumerate(cards):
            x0 = 48 + idx * (card_w + 16)
            draw.rounded_rectangle([(x0, y), (x0 + card_w, y + 128)], radius=18, fill=bg, outline=fg, width=2)
            draw.text((x0 + 20, y + 22), label, fill=(210, 215, 225), font=f_small)
            draw.text((x0 + 20, y + 62), val, fill=fg, font=f_kpi)

        # Content & Leads Row
        y = 388
        draw.rounded_rectangle([(48, y), (w - 48, y + 140)], radius=18, fill=(26, 29, 40), outline=(65, 72, 92), width=1)
        draw.text((76, y + 20), "CONTENT GROWTH & CLIENT LEADS (LAST 7 DAYS)", fill=(250, 187, 5), font=f_h2)
        stats_line = (
            f"Videos: {metrics['videos_published']}   |   Views: {metrics['total_views']:,}   |   "
            f"Avg Retention: {metrics['avg_retention_pct']}%   |   WhatsApp Leads: {metrics['new_whatsapp_leads']}   |   "
            f"Active AI Rules: {metrics['active_ai_rules']}"
        )
        draw.text((76, y + 74), stats_line, fill=(235, 238, 245), font=f_body)

        # Category Breakdown
        y = 560
        draw.rounded_rectangle([(48, y), (w - 48, y + 250)], radius=18, fill=(24, 27, 37), outline=(65, 72, 92), width=1)
        draw.text((76, y + 20), "CATEGORY BREAKDOWN (INCOME vs EXPENSE)", fill=(138, 180, 248), font=f_h2)
        cy = y + 68
        cats = metrics.get("category_breakdown") or {}
        if cats:
            for cat_name, vals in list(cats.items())[:6]:
                line = f"• {cat_name.upper():<18}  Income: BDT {vals['income']:>10,.0f}   |   Expense: BDT {vals['expense']:>10,.0f}"
                draw.text((76, cy), line, fill=(224, 228, 238), font=f_body)
                cy += 30
        else:
            draw.text((76, cy), "No ledger entries recorded in this period yet.", fill=(150, 158, 175), font=f_body)

        # AI Executive Summary & Next-Week Priorities
        y = 842
        draw.rounded_rectangle([(48, y), (w - 48, h - 76)], radius=18, fill=(24, 28, 40), outline=(155, 114, 203), width=2)
        draw.text((76, y + 24), "AI EXECUTIVE DIAGNOSIS & NEXT-WEEK PRIORITIES", fill=(197, 138, 249), font=f_h2)

        ty = y + 76
        headline = ai_summary.get("headline") or "Weekly Business & Content Overview"
        for ln in textwrap.wrap(headline, width=62):
            draw.text((76, ty), ln, fill=(250, 187, 5), font=f_body)
            ty += 32

        ty += 14
        summary_txt = ai_summary.get("bangla_executive_summary") or ""
        for ln in textwrap.wrap(summary_txt, width=68)[:12]:
            draw.text((76, ty), ln, fill=(232, 235, 242), font=f_body)
            ty += 30

        ty += 20
        draw.text((76, ty), "TOP 3 PRIORITIES FOR NEXT WEEK:", fill=(129, 201, 149), font=f_h2)
        ty += 42
        for i, act in enumerate(ai_summary.get("top_3_next_week_actions") or [], start=1):
            for ln in textwrap.wrap(f"{i}. {act}", width=66):
                if ty < h - 105:
                    draw.text((76, ty), ln, fill=(224, 234, 228), font=f_body)
                    ty += 30
            ty += 8

        draw.text(
            (48, h - 52),
            f"Generated automatically by Edge Assistant Pro on {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            fill=(130, 138, 155),
            font=f_small,
        )

        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(pdf_path), "PDF", resolution=150.0)
        return pdf_path

    # ------------------------------------------------------------------
    # Full Weekly Executive Report Generator (AI + PDF + Bangla Voice Note)
    # ------------------------------------------------------------------
    def generate_weekly_report(
        self,
        days: int = 7,
        voice_override: str = "bn-BD-NabanitaNeural",
        send_telegram: bool = False,
    ) -> dict[str, Any]:
        """Generate combined Weekly Finance + Growth report: AI summary, PDF file, Bangla MP3 voice note, and optional Telegram send."""
        metrics = self.get_period_metrics(days=days)

        ai_summary: dict[str, Any] = {
            "headline": f"Weekly Profit BDT {metrics['net_profit']:,.0f} | Views {metrics['total_views']:,}",
            "bangla_executive_summary": (
                f"গত {days} দিনে মোট আয় {metrics['total_income']:,.0f} টাকা, খরচ {metrics['total_expense']:,.0f} টাকা এবং "
                f"নিট মুনাফা {metrics['net_profit']:,.0f} টাকা। মোট {metrics['videos_published']}টি ভিডিও পাবলিশ হয়েছে।"
            ),
            "top_3_next_week_actions": [
                "সর্বোচ্চ রিটার্ন দেওয়া ফটো স্টুডিও প্যাকেজ নিয়ে ২টি ফেসবুক রিলস তৈরি করুন।",
                "নতুন WhatsApp লিডগুলোতে দ্রুত ফলো-আপ করে বুকিং কনফার্ম করুন।",
                "অপ্রয়োজনীয় খরচ কমিয়ে প্রফিট মার্জিন আরও বাড়ান।",
            ],
            "voice_script_bangla": (
                f"শুভ সন্ধ্যা বস। গত {days} দিনের এক্সিকিউটিভ রিপোর্ট তৈরি। আপনার মোট আয় হয়েছে "
                f"{int(metrics['total_income'])} টাকা, খরচ {int(metrics['total_expense'])} টাকা, আর নিট লাভ "
                f"{int(metrics['net_profit'])} টাকা। সামনের সপ্তাহে ফটো স্টুডিওর প্রমোশনাল রিলস এবং ক্লায়েন্ট ফলো-আপে ফোকাস করা সবচেয়ে ভালো হবে।"
            ),
        }

        if self.settings.gemini_api_key:
            try:
                prompt = (
                    "You are Edge Assistant — the executive CFO & Growth Director for a Bangladeshi Photo Studio & YouTube/Facebook creator.\n"
                    f"Real Last {days}-Day Metrics:\n"
                    f"- Total Income: BDT {metrics['total_income']:,.2f}\n"
                    f"- Total Expense: BDT {metrics['total_expense']:,.2f}\n"
                    f"- Net Profit: BDT {metrics['net_profit']:,.2f} (Margin {metrics['profit_margin_pct']}%)\n"
                    f"- Category Breakdown: {metrics['category_breakdown']}\n"
                    f"- Videos Published: {metrics['videos_published']} | Total Views: {metrics['total_views']} | Avg Retention: {metrics['avg_retention_pct']}%\n"
                    f"- New WhatsApp Leads: {metrics['new_whatsapp_leads']} | Active AI Rules: {metrics['active_ai_rules']}\n\n"
                    "Return structured JSON with:\n"
                    "- headline: concise executive headline (English or Bangla)\n"
                    "- bangla_executive_summary: 3-4 sharp sentences in natural Bangladeshi Bangla addressing Boss/Sir\n"
                    "- top_3_next_week_actions: list of 3 concrete, high-ROI Bangladeshi Bangla actions for next week\n"
                    "- voice_script_bangla: 4-5 smooth spoken Bangladeshi Bangla sentences (no markdown, no bullets) starting with 'বস,' for a Telegram voice note."
                )
                brain = GeminiBrain(api_key=self.settings.gemini_api_key, model=self.settings.gemini_model, db_path=self.settings.db_path)
                parsed = brain.generate_structured(prompt=prompt, schema=WeeklyBriefingAI, temperature=0.5)
                ai_summary = parsed.model_dump()
            except Exception as exc:
                logger.warning("Gemini weekly narrative fallback used: %s", exc)

        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")
        pdf_path = REPORTS_DIR / f"weekly_executive_report_{stamp}.pdf"
        self._render_executive_pdf(metrics, ai_summary, pdf_path)

        voice_path: Path | None = None
        try:
            from modules.voice_agent import EdgeBanglaTTS

            tts = EdgeBanglaTTS(
                voice=voice_override if voice_override.startswith(("bn-", "en-")) else "bn-BD-NabanitaNeural",
                rate="+4%",
            )
            voice_path = tts.synthesize(
                ai_summary.get("voice_script_bangla") or ai_summary["bangla_executive_summary"],
                REPORTS_DIR / f"weekly_voice_{stamp}",
                voice_override=voice_override,
                rate="+4%",
            )
        except Exception as exc:
            logger.warning("Weekly voice note TTS failed: %s", exc)

        report = {
            "metrics": metrics,
            "ai_summary": ai_summary,
            "pdf_path": str(pdf_path),
            "pdf_filename": pdf_path.name,
            "voice_path": str(voice_path) if voice_path else "",
            "voice_filename": voice_path.name if voice_path else "",
        }

        if send_telegram:
            report["telegram_result"] = self.send_report_to_telegram(report)

        from modules.video_providers import active_job
        if active_job.get() is None:
            from modules.operations import Ops
            delivery = (report.get("telegram_result") or {}).get("status","generated")
            try:
                Ops(self.settings).activity("weekly report",delivery,file=str(report.get("pdf_path","")),
                                            error="Telegram delivery" if delivery=="error" else "")
            except Exception as exc:
                logger.warning("Report history unavailable (%s)",type(exc).__name__)
        return report

    def send_report_to_telegram(self, report: dict[str, Any]) -> dict[str, Any]:
        """Send formatted text summary, Executive PDF, and Bangladeshi Bangla Voice Note to Telegram."""
        if self.settings.dry_run:
            return {"status": "dry_run", "message": "DRY_RUN enabled. Nothing was sent."}
        bot_token = (self.settings.telegram_bot_token or "").strip()
        chat_id = (self.settings.telegram_chat_id or "").strip()
        if not bot_token or not chat_id:
            return {
                "status": "missing_credentials",
                "message": "TELEGRAM_BOT_TOKEN এবং TELEGRAM_CHAT_ID সেট করা নেই। Settings & Keys ট্যাবে বসান।",
            }

        m = report["metrics"]
        ai = report["ai_summary"]
        actions_txt = "\n".join(f"{i}. {a}" for i, a in enumerate(ai.get("top_3_next_week_actions") or [], start=1))
        text_msg = (
            f"📊 *Edge Assistant — সাপ্তাহিক এক্সিকিউটিভ রিপোর্ট*\n"
            f"🗓️ {m['period_start']} → {m['period_end']}\n\n"
            f"💰 মোট আয়: ৳{m['total_income']:,.0f}\n"
            f"💸 মোট খরচ: ৳{m['total_expense']:,.0f}\n"
            f"📈 নিট মুনাফা: ৳{m['net_profit']:,.0f} ({m['profit_margin_pct']}%)\n"
            f"🎬 ভিডিও: {m['videos_published']} | 👁️ ভিউ: {m['total_views']:,} | 💬 WA লিড: {m['new_whatsapp_leads']}\n\n"
            f"✦ *বিশ্লেষণ:*\n{ai.get('bangla_executive_summary', '')}\n\n"
            f"🎯 *আগামী সপ্তাহের ৩টি অগ্রাধিকার:*\n{actions_txt}"
        )

        base = f"https://api.telegram.org/bot{bot_token}"
        def send(url: str, **kwargs: Any) -> None:
            response = requests.post(url, **kwargs)
            if not response.ok or not response.json().get("ok"):
                raise ValueError("Telegram rejected the request.")

        try:
            send(f"{base}/sendMessage", json={"chat_id": chat_id, "text": text_msg, "parse_mode": "Markdown"}, timeout=20)
            pdf_p = Path(report.get("pdf_path") or "")
            if pdf_p.is_file():
                with pdf_p.open("rb") as fh:
                    send(
                        f"{base}/sendDocument",
                        data={"chat_id": chat_id, "caption": "📄 Weekly Executive Analytics PDF"},
                        files={"document": (pdf_p.name, fh, "application/pdf")},
                        timeout=30,
                    )
            voice_p = Path(report.get("voice_path") or "")
            if voice_p.is_file():
                with voice_p.open("rb") as fh:
                    send(
                        f"{base}/sendAudio",
                        data={"chat_id": chat_id, "title": "Edge Assistant Weekly Bangla Briefing"},
                        files={"audio": (voice_p.name, fh, "audio/mpeg")},
                        timeout=30,
                    )
            return {"status": "sent", "message": "টেলিগ্রামে রিপোর্ট পাঠানো হয়েছে।"}
        except (requests.RequestException, OSError, ValueError):
            logger.warning("Telegram weekly report dispatch incomplete.")
            return {"status": "error", "message": "Telegram delivery incomplete."}
