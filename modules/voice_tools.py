"""Gemini Function Calling tools connecting the Bangla Voice Assistant to video_brain.db & pipeline."""

from __future__ import annotations

import logging
from typing import Any

from config.settings import Settings
from database.community_db import CommunityDB
from database.db import VideoBrainDB
from modules.executive_actions import ExecutiveActionEngine
from modules.executive_automation import ExecutiveAutomationEngine
from modules.knowledge_rag import BusinessKnowledgeRAG
from modules.multi_publisher import MultiPlatformEngine
from modules.operations import Ops
from modules.meter import measured
from modules.proactive_engine import ProactiveEngine
from modules.assistant_state import AssistantState
from modules.memory_store import AssistantMemoryStore
from modules.reminders_store import ReminderStore
from modules.trend_spy import TrendSpyEngine
from modules.weekly_report import WeeklyReportEngine

logger = logging.getLogger("modules.voice_tools")




class VoiceToolRegistry:
    """Binds SQLite & pipeline tools to a specific Settings/DB instance and records triggered actions."""

    def __init__(self, settings: Settings | None = None, db: VideoBrainDB | None = None) -> None:
        self.settings = settings or Settings()
        self.db = db or VideoBrainDB(self.settings.db_path)
        self.comm_db = CommunityDB(self.settings.db_path)
        self.state = AssistantState(self.settings.db_path)
        self.memory = AssistantMemoryStore(self.settings.db_path)
        self.reminders = ReminderStore(self.settings.db_path)
        self.exec_actions = ExecutiveActionEngine(settings=self.settings)
        self.automation = ExecutiveAutomationEngine(settings=self.settings)
        self.knowledge = BusinessKnowledgeRAG(settings=self.settings)
        self.proactive = ProactiveEngine(settings=self.settings)
        self.multi_pub = MultiPlatformEngine(settings=self.settings)
        self.trend_spy = TrendSpyEngine(settings=self.settings)
        self.weekly_report = WeeklyReportEngine(settings=self.settings)
        self.triggered_actions: list[str] = []

    def __deepcopy__(self, memo: dict[int, Any]) -> VoiceToolRegistry:
        return self

    def reset_turn_actions(self) -> None:
        self.triggered_actions.clear()

    def get_latest_video_report(self, limit: int = 3) -> dict[str, Any]:
        """Query videos and latest analytics_snapshots from video_brain.db (views, CTR, retention, engagement)."""
        self.triggered_actions.append(f"get_latest_video_report(limit={limit})")
        videos = self.db.list_videos(limit=max(1, min(10, int(limit))))
        if not videos:
            return {"count": 0, "videos": [], "message": "No videos found in video_brain.db yet."}

        all_analytics = self.db.list_analytics_overview(limit=50)
        latest_by_vid: dict[int, dict[str, Any]] = {}
        for snap in all_analytics:
            vid = snap["id"]
            if vid not in latest_by_vid:
                latest_by_vid[vid] = snap

        report_rows: list[dict[str, Any]] = []
        for v in videos:
            snap = latest_by_vid.get(v["id"]) or {}
            report_rows.append(
                {
                    "video_id": v["id"],
                    "platform": v["platform"],
                    "format": v["format"],
                    "title": v["title"],
                    "topic": v["topic"],
                    "published_at": v["published_at"],
                    "views": int(snap.get("views", 0)),
                    "impressions": int(snap.get("impressions", 0)),
                    "ctr_percent": float(snap.get("ctr", 0.0)),
                    "retention_percent": float(snap.get("retention_percent", 0.0)),
                    "likes": int(snap.get("likes", 0)),
                    "comments": int(snap.get("comments", 0)),
                    "shares": int(snap.get("shares", 0)),
                }
            )
        return {"count": len(report_rows), "videos": report_rows}

    def get_pending_suggestions(self, min_score: int = 6) -> dict[str, Any]:
        """Fetch top unused viewer suggestions with priority_score >= min_score from viewer_suggestions."""
        self.triggered_actions.append(f"get_pending_suggestions(min_score={min_score})")
        rows = self.comm_db.get_pending_suggestions(min_score=int(min_score), limit=10)
        return {
            "count": len(rows),
            "suggestions": [
                {
                    "id": r["id"],
                    "platform": r["platform"],
                    "topic": r["extracted_topic"],
                    "priority_score": r["priority_score"],
                    "raw_comment": r["raw_comment"][:120],
                }
                for r in rows
            ],
        }

    def get_active_ai_learnings(self, limit: int = 5) -> dict[str, Any]:
        """Fetch recent active self-correction rules from ai_learnings."""
        self.triggered_actions.append(f"get_active_ai_learnings(limit={limit})")
        rows = self.db.get_active_learnings(limit=max(1, min(15, int(limit))))
        return {
            "count": len(rows),
            "learnings": [
                {
                    "id": r["id"],
                    "tag": r["performance_tag"],
                    "root_cause": r["root_cause"],
                    "actionable_rule": r["actionable_rule"],
                }
                for r in rows
            ],
        }

    def trigger_video_generation(
        self,
        topic: str,
        video_format: str = "short",
        is_part_two_of_video_id: int | None = None,
    ) -> dict[str, Any]:
        """
        Request background video generation and publishing. Report the returned status.
        If is_part_two_of_video_id is provided, loads the original video's title, hook,
        analytics, and recent viewer comments as context for Part 2.
        Dry run renders locally.
        """
        fmt = "long" if str(video_format).lower().strip() == "long" else "short"
        enriched_topic = topic.strip()
        part2_context = ""

        if is_part_two_of_video_id is not None:
            part2_context = self._build_part_two_context(int(is_part_two_of_video_id))
            if part2_context:
                enriched_topic = f"{enriched_topic} (Part 2 — {part2_context})"

        self.triggered_actions.append("request_video")
        return self.state.request_action(self.settings, "video",{"topic":enriched_topic,"format":fmt,"dry_run":self.settings.dry_run,
            "destinations":[self.settings.fb_page_id,self.settings.telegram_chat_id,self.settings.youtube_channel_id]})

    def get_system_status(self) -> dict[str, Any]:
        """Return whether any video job is currently running, last log/cron timestamp, and recent errors."""
        self.triggered_actions.append("get_system_status()")

        ops = Ops(self.settings)
        running_jobs = [{key: job[key] for key in ("id","topic","status")}
                        for job in ops.jobs() if job["status"] in ("running","publishing")]

        log_path = self.settings.log_file
        last_activity = "No logs yet"
        recent_errors: list[str] = []
        if log_path.exists():
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if lines:
                last_activity = lines[-1][:120]
            recent_errors = [ln[:160] for ln in lines[-200:] if "ERROR" in ln or "CRITICAL" in ln][-5:]

        return {
            "mode": "dry_run" if self.settings.dry_run else "live",
            "health": ops.health(),
            "facebook_auto_reply": {
                "poller_24_7_ready": bool(self.settings.fb_page_id and self.settings.fb_page_access_token),
                "poll_interval_sec": 15,
                "webhook_url": (self.settings.public_base_url or "https://assistent.edgetec.org").rstrip("/") + "/webhook",
                "tolet24_assistant_enabled": bool(self.settings.tolet24_fb_assistant),
                "live_sending_active": bool(self.settings.fb_page_id and self.settings.fb_page_access_token and not self.settings.dry_run),
                "dry_run_blocking": bool(self.settings.dry_run),
            },
            "video_job_running": len(running_jobs) > 0,
            "running_jobs": running_jobs,
            "last_log_entry": last_activity,
            "recent_error_count": len(recent_errors),
            "recent_errors": recent_errors,
        }

    def _build_part_two_context(self, video_id: int) -> str:
        videos = self.db.list_videos(limit=100)
        original = next((v for v in videos if v["id"] == video_id), None)
        if not original:
            return ""
        analytics = self.db.list_analytics_overview(limit=100)
        snap = next((a for a in analytics if a["id"] == video_id), None)
        interactions = self.db.list_interactions(limit=5)
        sample_comments = "; ".join(it["user_text"][:60] for it in interactions[:3])
        parts = [f"Follow-up to '{original['title']}' (Hook: {original['hook_text'][:80]})"]
        if snap:
            parts.append(f"Part 1 got {snap['views']} views and {snap['retention_percent']}% retention")
        if sample_comments:
            parts.append(f"Viewer comments: {sample_comments}")
        return " | ".join(parts)

    def search_live_web(self, query: str) -> dict[str, Any]:
        """
        Search the live internet for real-time facts, Bangladesh market prices, current news,
        weather, tech updates, photo studio trends, or any up-to-date information.
        """
        import html as html_lib
        import re
        import xml.etree.ElementTree as ET
        import requests
        from google import genai
        from google.genai import types

        clean_query = " ".join((query or "").split())[:200]
        self.triggered_actions.append(f"search_live_web('{clean_query[:40]}')")
        if not clean_query:
            return {"query": "", "results": [], "note": "Empty query."}

        # 1) Try native Gemini Google Search Grounding first (fast timeout)
        if self.settings.gemini_api_key:
            try:
                client = genai.Client(api_key=self.settings.gemini_api_key, http_options={"retry_options": {"attempts": 1}, "timeout": 6_000})
                resp = measured(client.models.generate_content, _key=self.settings.gemini_api_key, _db_path=self.settings.db_path,
                    model=self.settings.gemini_model or "gemini-3.5-flash-lite",
                    contents=f"Give concise, accurate, up-to-date factual answer for: {clean_query}",
                    config=types.GenerateContentConfig(
                        max_output_tokens=260,
                        tools=[types.Tool(google_search=types.GoogleSearch())],
                        thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
                    ),
                )
                if resp.text and resp.text.strip():
                    return {"query": clean_query, "source": "google_search_grounding", "summary": resp.text.strip()}
            except Exception as exc:
                logger.info("Gemini Search Grounding unavailable (%s), using web fallback.", type(exc).__name__)

        # 2) Free reliable fallback: DuckDuckGo HTML + Google News RSS (Bangladesh + Global)
        snippets: list[str] = []
        headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}
        try:
            ddg = requests.post(
                "https://html.duckduckgo.com/html/",
                data={"q": clean_query},
                headers=headers,
                timeout=6,
            )
            if ddg.ok:
                raw_snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', ddg.text, flags=re.S)
                for s in raw_snips[:5]:
                    cleaned = html_lib.unescape(re.sub(r"<[^>]+>", "", s)).strip()
                    if cleaned:
                        snippets.append(cleaned)
        except Exception as exc:
            logger.warning("DuckDuckGo fallback search failed: %s", exc)

        headlines: list[str] = []
        try:
            rss = requests.get(
                "https://news.google.com/rss/search",
                params={"q": clean_query, "hl": "bn", "gl": "BD", "ceid": "BD:bn"},
                headers=headers,
                timeout=6,
            )
            if rss.ok:
                root = ET.fromstring(rss.text)
                headlines = [
                    el.text.strip()
                    for el in root.findall(".//item/title")[:5]
                    if el.text and el.text.strip()
                ]
        except Exception as exc:
            logger.warning("Google News RSS fallback failed: %s", exc)

        return {
            "query": clean_query,
            "source": "web_fallback",
            "snippets": snippets,
            "headlines": headlines,
            "note": "" if (snippets or headlines) else "Live web results unavailable right now; answer honestly from expertise.",
        }

    def get_live_industry_updates(self, topic: str = "photo studio photography AI business trends") -> dict[str, Any]:
        """Fetch live real-time news and trend headlines (e.g., photo studio, photography, business ideas) via Google News RSS."""
        import xml.etree.ElementTree as ET
        import requests

        self.triggered_actions.append(f"get_live_industry_updates('{topic[:40]}')")
        try:
            resp = requests.get(
                "https://news.google.com/rss/search",
                params={"q": topic, "hl": "en-US", "gl": "US", "ceid": "US:en"},
                timeout=10,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            resp.raise_for_status()
            root = ET.fromstring(resp.text)
            headlines = [
                el.text.strip()
                for el in root.findall(".//item/title")[:6]
                if el.text and el.text.strip()
            ]
            return {"topic": topic, "headlines": headlines}
        except Exception as exc:
            logger.warning("Live industry update fetch failed: %s", exc)
            return {"topic": topic, "headlines": [], "note": "Live feed temporarily unreachable; answer from expertise."}

    def remember_fact(self, category: str, fact_key: str, fact_value: str) -> dict[str, Any]:
        """
        On explicit request, save a permanent fact into Long-Term Memory (e.g., Photo Studio name, location, package prices,
        business goals, client targets, or important decisions) so Edge Assistant remembers it forever.
        category should be one of: 'photo_studio', 'business', 'personal', 'decision'.
        """
        self.triggered_actions.append(f"remember_fact({fact_key})")
        return self.state.request_action(self.settings, "memory",dict(category=category,fact_key=fact_key,fact_value=fact_value))

    def add_reminder(
        self,
        title: str,
        due_at: str = "",
        category: str = "work",
        priority: str = "normal",
    ) -> dict[str, Any]:
        """
        Schedule a smart reminder for the Boss/Sir in SQLite.
        - title: Clear reminder description in Bangla or English (e.g., 'ক্লায়েন্টের ওয়েডিং অ্যালবাম ডেলিভারি').
        - due_at: Local date & time in 'YYYY-MM-DD HH:MM' format (calculate from CURRENT LOCAL TIME in snapshot).
        - category: One of 'photo_studio', 'client', 'video', 'work', 'personal'.
        - priority: One of 'high', 'normal', 'low'.
        """
        self.triggered_actions.append(f"add_reminder({title[:35]})")
        saved = self.reminders.add_reminder(title=title, due_at=due_at, category=category, priority=priority)
        logger.info("Scheduled reminder #%s at %s: %s", saved.get("id"), saved.get("due_at"), title)
        return {"status": "scheduled", "reminder": saved}

    def list_upcoming_reminders(self, limit: int = 10) -> dict[str, Any]:
        """Return pending upcoming and overdue reminders from SQLite."""
        self.triggered_actions.append("list_upcoming_reminders()")
        rows = self.reminders.list_reminders(status="pending", limit=max(1, min(30, int(limit))))
        return {"count": len(rows), "reminders": rows}

    def complete_reminder(self, reminder_id: int) -> dict[str, Any]:
        """Mark a pending reminder as completed/done by its numeric ID."""
        self.triggered_actions.append(f"complete_reminder(#{reminder_id})")
        self.reminders.mark_done(int(reminder_id))
        return {"status": "done", "reminder_id": int(reminder_id)}

    def create_facebook_post_draft(
        self,
        topic: str,
        offer_details: str = "",
        publish_now: bool = False,
    ) -> dict[str, Any]:
        """
        Draft a high-converting Bangladeshi Bangla Facebook Page offer/promotional post and save it.
        Set publish_now=True ONLY if the Boss/Sir explicitly asks to publish it live to Facebook right now.
        """
        self.triggered_actions.append(
            f"create_facebook_post_draft('{topic[:30]}', publish={bool(publish_now)})"
        )
        saved = self.exec_actions.draft_facebook_offer_post(
            topic=topic,
            offer_details=offer_details,
            publish_now=False,
        )
        if publish_now:
            return self.publish_saved_post_to_facebook(saved["id"])
        return {
            "id": saved["id"],
            "title": saved["title"],
            "status": saved["status"],
            "preview": saved["content"][:220],
            "publish_result": saved.get("publish_result"),
        }

    def create_client_proposal(
        self,
        client_name: str,
        service_type: str,
        package_or_budget: str = "",
    ) -> dict[str, Any]:
        """
        Create a polished Bangladeshi Bangla WhatsApp/Messenger client quotation & proposal
        (e.g., for wedding photography, portrait shoot, product shoot, or video editing) and save it.
        """
        self.triggered_actions.append(f"create_client_proposal('{client_name}', '{service_type[:25]}')")
        saved = self.exec_actions.draft_client_proposal(
            client_name=client_name,
            service_type=service_type,
            package_or_budget=package_or_budget,
        )
        return {
            "id": saved["id"],
            "title": saved["title"],
            "status": saved["status"],
            "preview": saved["content"][:220],
        }

    def publish_saved_post_to_facebook(self, deliverable_id: int) -> dict[str, Any]:
        """Publish an existing saved draft/post (by numeric ID) directly to the connected Facebook Page."""
        self.triggered_actions.append(f"publish_saved_post_to_facebook(#{deliverable_id})")
        return self.state.draft(self.settings,"facebook",int(deliverable_id))

    def send_draft_to_telegram(self, deliverable_id: int) -> dict[str, Any]:
        """Send an existing saved draft or client proposal (by numeric ID) directly to the Boss's Telegram."""
        self.triggered_actions.append(f"send_draft_to_telegram(#{deliverable_id})")
        return self.state.draft(self.settings,"telegram",int(deliverable_id))

    def scan_competitor_trends(self) -> dict[str, Any]:
        """Scan all tracked YouTube/Facebook competitor channels and return top viral outlier videos and Bangla counter-topics."""
        self.triggered_actions.append("scan_competitor_trends()")
        res = self.trend_spy.scan_all_competitors(max_outliers_per_channel=2)
        return {
            "scanned_channels": res.get("scanned_channels", 0),
            "outliers_found": res.get("outliers_found", 0),
            "top_outliers": [
                {
                    "channel": o.get("channel_name"),
                    "title": o.get("video_title"),
                    "views": o.get("views"),
                    "outlier_score": o.get("outlier_score"),
                    "bangla_counter_topic": o.get("bangla_counter_topic"),
                    "bangla_hook": o.get("bangla_hook"),
                }
                for o in (res.get("outliers") or [])[:4]
            ],
        }

    def ab_test_viral_titles(
        self,
        topic: str,
        title_a: str,
        title_b: str,
        platform: str = "youtube",
    ) -> dict[str, Any]:
        """Compare two video title/hook options (A vs B) and predict which gets higher CTR for Bangladeshi viewers."""
        self.triggered_actions.append("ab_test_viral_titles()")
        return self.trend_spy.ab_test_variants(
            topic=topic,
            title_a=title_a,
            thumb_a="",
            title_b=title_b,
            thumb_b="",
            platform=platform,
        )

    def record_finance_entry(
        self,
        entry_type: str,
        amount: float,
        category: str = "photo_studio",
        note: str = "",
    ) -> dict[str, Any]:
        """Log a business income or expense entry in BDT into business_ledger via voice command."""
        self.triggered_actions.append(f"record_finance_entry({entry_type}, ৳{amount})")
        return self.state.request_action(self.settings, "ledger",{"entry_type":entry_type,"category":category,
                                            "amount":float(amount),"note":note})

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
        """
        Book a client photo shoot or business meeting in SQLite, auto-schedule a 2-hour prior reminder,
        and generate a downloadable .ics calendar invite file. event_datetime should be 'YYYY-MM-DD HH:MM'.
        """
        self.triggered_actions.append(f"book_client_appointment({client_name})")
        booking = self.automation.book_client_appointment(
            client_name=client_name,
            service_type=service_type,
            event_datetime=event_datetime,
            phone=phone,
            package_amount=package_amount,
            advance_paid=advance_paid,
            location=location,
            notes=notes,
        )
        return {"status": "booked", "booking": booking}

    def list_client_bookings(self, limit: int = 10) -> dict[str, Any]:
        """List upcoming confirmed client shoot/meeting bookings and any unpaid balance dues."""
        self.triggered_actions.append("list_client_bookings()")
        rows = self.automation.list_client_bookings(limit=limit, status="confirmed")
        return {"count": len(rows), "bookings": rows}

    def create_pdf_invoice_or_quotation(
        self,
        doc_type: str,
        client_name: str,
        items_summary: str,
        total_amount_bdt: float,
        advance_paid_bdt: float = 0.0,
        client_phone: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        """
        Generate a branded downloadable PDF invoice or quotation for a client (doc_type: 'invoice' or 'quotation').
        """
        self.triggered_actions.append(f"create_pdf_{doc_type}({client_name})")
        return self.automation.generate_pdf_document(
            doc_type=doc_type,
            client_name=client_name,
            items_summary=items_summary,
            total_amount_bdt=total_amount_bdt,
            advance_paid_bdt=advance_paid_bdt,
            client_phone=client_phone,
            notes=notes,
        )

    def draft_or_send_email(
        self,
        recipient_email: str,
        subject: str,
        topic_or_points: str,
        send_now: bool = False,
    ) -> dict[str, Any]:
        """
        Draft a professional email for a client or partner. Use send_now=True only when explicitly asked to send it.
        """
        self.triggered_actions.append(f"draft_or_send_email({recipient_email})")
        saved = self.automation.draft_email(recipient_email, subject, topic_or_points)
        if send_now:
            body_text = saved["content"].split("\n\n", 1)[-1]
            approval = self.state.request_action(self.settings,
                "email",
                {
                    "to": recipient_email.strip(),
                    "subject": subject.strip(),
                    "body": body_text,
                    "title": saved["title"],
                    "content": body_text,
                    "destination": recipient_email.strip(),
                    "dry_run": self.settings.dry_run,
                },
            )
            return {"status": approval["status"], "draft": saved, "approval": approval}
        return {"status": "drafted", "draft": saved}

    def list_whatsapp_leads(self, limit: int = 10) -> dict[str, Any]:
        """List recent customer inquiries and leads captured from WhatsApp Business."""
        self.triggered_actions.append("list_whatsapp_leads()")
        leads = self.multi_pub.list_whatsapp_leads(limit=max(1, min(30, int(limit))))
        return {"count": len(leads), "leads": leads}

    def send_whatsapp_message(self, to_phone: str, message_text: str) -> dict[str, Any]:
        """Send a WhatsApp Business message only on explicit request."""
        self.triggered_actions.append(f"send_whatsapp_message({to_phone})")
        return self.state.request_action(self.settings,
            "whatsapp",
            {
                "to_phone": to_phone.strip(),
                "text": message_text.strip(),
                "title": f"WhatsApp → {to_phone.strip()}",
                "content": message_text.strip(),
                "destination": to_phone.strip(),
                "dry_run": self.settings.dry_run,
            },
        )

    def launch_full_campaign(
        self,
        topic: str,
        offer_details: str = "",
        video_format: str = "short",
        schedule_datetime: str = "",
    ) -> dict[str, Any]:
        """
        One-command multi-step campaign automation:
        1) Drafts a high-converting Bangladeshi Bangla Facebook promotional post,
        2) Sets a launch reminder (schedule_datetime in 'YYYY-MM-DD HH:MM' or tomorrow evening),
        3) Requests a video job from the background worker.
        """
        self.triggered_actions.append(f"launch_full_campaign({topic[:35]})")
        post = self.exec_actions.draft_facebook_offer_post(topic=topic, offer_details=offer_details, publish_now=False)
        reminder = self.reminders.add_reminder(
            title=f"ক্যাম্পেইন পাবলিশ চেক: {topic[:50]}",
            due_at=schedule_datetime,
            category="video",
            priority="high",
        )
        video_approval = self.trigger_video_generation(topic=topic, video_format=video_format)
        return {
            "status": "campaign_prepared",
            "facebook_post_id": post.get("id"),
            "facebook_post_title": post.get("title"),
            "reminder_id": reminder.get("id"),
            "reminder_due_at": reminder.get("due_at"),
            "video_approval": video_approval,
        }

    def generate_executive_report(self, days: int = 7) -> dict[str, Any]:
        """Generate a fresh combined Income, Expense, Views & Leads executive PDF report on demand."""
        self.triggered_actions.append(f"generate_executive_report(days={days})")
        report = self.weekly_report.generate_weekly_report(days=max(1, min(90, int(days))), send_telegram=False)
        fname = Path(report["pdf_path"]).name
        return {
            "status": "generated",
            "days": days,
            "download_url": f"/reports/download/{fname}",
            "metrics": report.get("metrics", {}),
        }

    def get_connected_facebook_page(self) -> dict[str, Any]:
        """Fetch live connected Facebook Page name, ID, category, and follower count from Meta Graph API."""
        self.triggered_actions.append("get_connected_facebook_page()")
        page_id = (self.settings.fb_page_id or "").strip()
        token = (self.settings.fb_page_access_token or "").strip()
        if not page_id or not token:
            return {"connected": False, "message": "Facebook Page ID বা Page Access Token সেট করা নেই।"}
        try:
            import requests
            r = requests.get(
                f"https://graph.facebook.com/v21.0/{page_id}",
                params={"fields": "id,name,category,fan_count,followers_count,link"},
                headers={"Authorization": f"Bearer {token}"},
                timeout=8,
            )
            data = r.json()
            if r.status_code == 200 and data.get("id"):
                return {
                    "connected": True,
                    "page_id": data.get("id"),
                    "page_name": data.get("name", ""),
                    "category": data.get("category", ""),
                    "likes": data.get("fan_count"),
                    "followers": data.get("followers_count"),
                    "link": data.get("link", ""),
                }
            err = (data.get("error") or {}).get("message") or f"HTTP {r.status_code}"
            return {"connected": False, "page_id": page_id, "error": err}
        except Exception as exc:
            return {"connected": False, "page_id": page_id, "error": str(exc)[:160]}

    def get_all_connected_sites_and_details(self) -> dict[str, Any]:
        """Fetch real-time names, stats, and live status for ALL connected sites & platforms (Facebook Page, YouTube Channel, ToLet24 Edge API, Instagram, WhatsApp, Telegram, Stock Media)."""
        import concurrent.futures
        import requests
        from modules.tolet24_assistant import ToLet24Client

        self.triggered_actions.append("get_all_connected_sites_and_details()")
        cfg = self.settings

        def _fb() -> dict[str, Any]:
            return self.get_connected_facebook_page()

        def _yt() -> dict[str, Any]:
            ch_id = (cfg.youtube_channel_id or "").strip()
            api_key = (cfg.youtube_api_key or "").strip()
            if not ch_id or not api_key:
                return {"connected": False, "message": "YouTube Channel ID বা Data API Key সেট করা নেই।"}
            try:
                r = requests.get(
                    "https://www.googleapis.com/youtube/v3/channels",
                    params={"part": "snippet,statistics", "id": ch_id, "key": api_key},
                    timeout=6,
                )
                items = (r.json() or {}).get("items") or []
                if r.status_code == 200 and items:
                    sn = items[0].get("snippet") or {}
                    st = items[0].get("statistics") or {}
                    return {
                        "connected": True,
                        "channel_id": ch_id,
                        "channel_name": sn.get("title", ""),
                        "handle": sn.get("customUrl", ""),
                        "subscribers": st.get("subscriberCount"),
                        "total_views": st.get("viewCount"),
                        "video_count": st.get("videoCount"),
                    }
                return {"connected": False, "channel_id": ch_id, "error": f"HTTP {r.status_code}"}
            except Exception as exc:
                return {"connected": False, "channel_id": ch_id, "error": str(exc)[:120]}

        def _tolet24() -> dict[str, Any]:
            if not cfg.tolet24_fb_assistant or not cfg.tolet24_api_base or not cfg.tolet24_api_key:
                return {"connected": False, "site": "https://tolet24.com", "message": "ToLet24 Edge API Key বা Base URL সেট করা নেই।"}
            client = ToLet24Client(
                base_url=cfg.tolet24_api_base,
                api_key=cfg.tolet24_api_key,
                env=cfg.tolet24_env,
                timeout=6,
            )
            areas_res = client.list_areas()
            if areas_res.get("error"):
                return {"connected": False, "site": "https://tolet24.com", "api_base": cfg.tolet24_api_base, "error": areas_res["error"]}
            raw_areas = areas_res.get("areas")
            area_list = raw_areas if isinstance(raw_areas, list) else (raw_areas.get("areas") or raw_areas.get("data") or [] if isinstance(raw_areas, dict) else [])
            return {
                "connected": True,
                "site": "https://tolet24.com",
                "api_base": cfg.tolet24_api_base,
                "env": cfg.tolet24_env,
                "areas_count": len(area_list),
                "sample_areas": area_list[:10],
            }

        def _ig() -> dict[str, Any]:
            ig_id = (cfg.ig_business_account_id or "").strip()
            tok = (cfg.fb_page_access_token or "").strip()
            if not ig_id or not tok:
                return {"connected": False}
            try:
                r = requests.get(
                    f"https://graph.facebook.com/v21.0/{ig_id}",
                    params={"fields": "id,username,followers_count,media_count", "access_token": tok},
                    timeout=6,
                )
                d = r.json()
                if r.status_code == 200 and d.get("id"):
                    return {"connected": True, "username": d.get("username", ""), "followers": d.get("followers_count"), "media_count": d.get("media_count")}
                return {"connected": False, "error": f"HTTP {r.status_code}"}
            except Exception as exc:
                return {"connected": False, "error": str(exc)[:100]}

        def _wa() -> dict[str, Any]:
            pid = (cfg.whatsapp_phone_number_id or "").strip()
            tok = (cfg.whatsapp_access_token or cfg.fb_page_access_token or "").strip()
            if not pid or not tok:
                return {"connected": False}
            try:
                r = requests.get(
                    f"https://graph.facebook.com/v21.0/{pid}",
                    params={"fields": "id,display_phone_number,verified_name", "access_token": tok},
                    timeout=6,
                )
                d = r.json()
                if r.status_code == 200 and d.get("id"):
                    return {"connected": True, "phone": d.get("display_phone_number", ""), "verified_name": d.get("verified_name", "")}
                return {"connected": False, "error": f"HTTP {r.status_code}"}
            except Exception as exc:
                return {"connected": False, "error": str(exc)[:100]}

        def _tg() -> dict[str, Any]:
            tok = (cfg.telegram_bot_token or "").strip()
            if not tok:
                return {"connected": False}
            try:
                r = requests.get(f"https://api.telegram.org/bot{tok}/getMe", timeout=6)
                d = r.json()
                if d.get("ok"):
                    return {"connected": True, "bot_username": "@" + str((d.get("result") or {}).get("username", ""))}
                return {"connected": False}
            except Exception:
                return {"connected": False}

        tasks = {
            "facebook_page": _fb,
            "youtube_channel": _yt,
            "tolet24": _tolet24,
            "instagram": _ig,
            "whatsapp": _wa,
            "telegram": _tg,
        }
        results: dict[str, Any] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            futs = {k: pool.submit(fn) for k, fn in tasks.items()}
            for k, fut in futs.items():
                try:
                    results[k] = fut.result(timeout=8)
                except Exception as exc:
                    results[k] = {"connected": False, "error": str(exc)[:100]}

        results["stock_media"] = {
            "pixabay": bool(cfg.all_pixabay_keys()),
            "pexels": bool(cfg.pexels_api_key),
            "unsplash": bool(cfg.unsplash_access_key),
            "freesound": bool(cfg.freesound_api_key),
            "wikimedia_commons": bool(cfg.enable_wikimedia_commons),
            "openverse": bool(cfg.enable_openverse),
        }
        results["facebook_auto_reply"] = {
            "poller_24_7_ready": bool(cfg.fb_page_id and cfg.fb_page_access_token),
            "poll_interval_sec": 15,
            "webhook_url": (cfg.public_base_url or "https://assistent.edgetec.org").rstrip("/") + "/webhook",
            "tolet24_assistant_enabled": bool(cfg.tolet24_fb_assistant),
            "live_sending_active": bool(cfg.fb_page_id and cfg.fb_page_access_token and not cfg.dry_run),
            "dry_run_blocking": bool(cfg.dry_run),
        }
        results["app_domain"] = cfg.public_base_url or "https://assistent.edgetec.org"
        return results

    def get_tolet24_live_summary(self) -> dict[str, Any]:
        """Get the exact real-time LIFETIME summary of ToLet24 (https://tolet24.com): exact total listings across ALL pages, top areas with counts, and latest listings."""
        from modules.tolet24_assistant import ToLet24Client
        self.triggered_actions.append("get_tolet24_live_summary()")
        client = ToLet24Client(
            base_url=self.settings.tolet24_api_base,
            api_key=self.settings.tolet24_api_key,
            env=self.settings.tolet24_env,
            search_url=self.settings.tolet24_search_url,
            timeout=15,
        )
        full = client.filter_lifetime_listings()
        items = full.get("listings") or []
        compact_latest = [
            {k: v for k, v in item.items() if v not in ("", None, [])}
            for item in items[:10]
        ]
        return {
            "ok": len(items) > 0,
            "site": "https://tolet24.com",
            "lifetime_total_listings": full.get("lifetime_total_on_site", len(items)),
            "top_areas_breakdown": full.get("top_matching_areas", []),
            "latest_listings": compact_latest,
        }

    def search_tolet24_listings(
        self,
        area: str = "",
        max_rent: int | None = None,
        min_rent: int | None = None,
        bedroom: int | None = None,
        tenant_type: str = "",
        gender: str = "",
        q: str = "",
        limit: int = 25,
        page: int = 1,
        fetch_all: bool = True,
    ) -> dict[str, Any]:
        """Search & filter across ALL lifetime listings on ToLet24 (no 100-item cap) by area, rent, bedroom, tenant_type, gender, or keyword."""
        from modules.tolet24_assistant import ToLet24Client
        self.triggered_actions.append(f"search_tolet24_listings(area={area!r}, max_rent={max_rent!r}, page={page})")
        client = ToLet24Client(
            base_url=self.settings.tolet24_api_base,
            api_key=self.settings.tolet24_api_key,
            env=self.settings.tolet24_env,
            search_url=self.settings.tolet24_search_url,
            timeout=15,
        )
        full = client.filter_lifetime_listings(
            area=area,
            q=q,
            min_rent=min_rent,
            max_rent=max_rent,
            bedroom=bedroom,
            gender=gender,
            tenant_type=tenant_type,
        )
        all_matched = full.get("listings") or []
        per_page = max(1, min(int(limit), 50)) if int(limit) > 0 else 25
        start_idx = (max(1, int(page)) - 1) * per_page
        page_slice = all_matched[start_idx : start_idx + per_page]
        compact = [
            {k: v for k, v in item.items() if v not in ("", None, [])}
            for item in page_slice
        ]
        return {
            "lifetime_total_on_site": full.get("lifetime_total_on_site", 0),
            "total_matching": len(all_matched),
            "page": max(1, int(page)),
            "showing_count": len(compact),
            "top_matching_areas": full.get("top_matching_areas", []),
            "listings": compact,
            "env": full.get("env", self.settings.tolet24_env),
        }

    def get_tolet24_site_knowledge(self, topic: str = "") -> dict[str, Any]:
        """Fetch official grounded information from ToLet24 (About, Services, Contact, Terms, Privacy, Refund, Advertising)."""
        from modules.tolet24_assistant import ToLet24Client
        self.triggered_actions.append(f"get_tolet24_site_knowledge(q={topic!r})")
        client = ToLet24Client(
            base_url=self.settings.tolet24_api_base,
            api_key=self.settings.tolet24_api_key,
            env=self.settings.tolet24_env,
            knowledge_url=self.settings.tolet24_knowledge_url,
        )
        return client.get_site_knowledge(topic=topic)

    def list_tolet24_areas(self) -> dict[str, Any]:
        """List all rental areas currently supported on ToLet24."""
        from modules.tolet24_assistant import ToLet24Client
        self.triggered_actions.append("list_tolet24_areas()")
        client = ToLet24Client(
            base_url=self.settings.tolet24_api_base,
            api_key=self.settings.tolet24_api_key,
            env=self.settings.tolet24_env,
        )
        return client.list_areas()

    def read_facebook_page_posts(self, limit: int = 50, fetch_all: bool = False) -> dict[str, Any]:
        """Read posts published on the connected Facebook Page with full cursor pagination (no artificial limit)."""
        import requests
        self.triggered_actions.append(f"read_facebook_page_posts(limit={limit}, fetch_all={fetch_all})")
        page_id = (self.settings.fb_page_id or "").strip()
        token = (self.settings.fb_page_access_token or "").strip()
        if not page_id or not token:
            return {"ok": False, "error": "Facebook Page ID বা Page Access Token সেট করা নেই।"}
        target = 0 if fetch_all or int(limit) <= 0 else int(limit)
        posts: list[dict[str, Any]] = []
        next_url: str | None = f"https://graph.facebook.com/v21.0/{page_id}/posts"
        params: dict[str, Any] | None = {
            "fields": "id,message,story,created_time,permalink_url,likes.summary(true),comments.summary(true)",
            "limit": 100 if target == 0 else min(target, 100),
            "access_token": token,
        }
        try:
            for _ in range(25):
                if not next_url:
                    break
                r = requests.get(next_url, params=params, timeout=12)
                params = None
                data = r.json()
                if r.status_code != 200:
                    err = (data.get("error") or {}).get("message") or f"HTTP {r.status_code}"
                    return {"ok": False, "error": err, "hint": "Token-এ pages_read_engagement ও pages_read_user_content পারমিশন থাকতে হবে।"}
                for p in (data.get("data") or []):
                    posts.append({
                        "post_id": p.get("id", ""),
                        "text": (p.get("message") or p.get("story") or "(মিডিয়া/ছবি পোস্ট)")[:400],
                        "created_time": p.get("created_time", ""),
                        "likes": ((p.get("likes") or {}).get("summary") or {}).get("total_count", 0),
                        "comments_count": ((p.get("comments") or {}).get("summary") or {}).get("total_count", 0),
                        "url": p.get("permalink_url", ""),
                    })
                    if target and len(posts) >= target:
                        break
                if target and len(posts) >= target:
                    break
                next_url = ((data.get("paging") or {}).get("next")) if (fetch_all or target == 0 or len(posts) < target) else None
            return {"ok": True, "count": len(posts), "posts": posts}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:180], "posts": posts}

    def read_facebook_post_comments(self, post_id: str = "", limit: int = 100, fetch_all: bool = False) -> dict[str, Any]:
        """Read live comments from a specific Facebook post_id, or across Page posts with full cursor pagination."""
        import requests
        self.triggered_actions.append(f"read_facebook_post_comments(post_id={post_id!r}, limit={limit})")
        page_id = (self.settings.fb_page_id or "").strip()
        token = (self.settings.fb_page_access_token or "").strip()
        if not page_id or not token:
            return {"ok": False, "error": "Facebook Page ID বা Page Access Token সেট করা নেই।"}
        target = 0 if fetch_all or int(limit) <= 0 else int(limit)
        try:
            comments_out: list[dict[str, Any]] = []
            if post_id.strip():
                next_url: str | None = f"https://graph.facebook.com/v21.0/{post_id.strip()}/comments"
                params: dict[str, Any] | None = {
                    "fields": "id,message,from,created_time,comment_count",
                    "order": "reverse_chronological",
                    "limit": 100 if target == 0 else min(target, 100),
                    "access_token": token,
                }
                for _ in range(25):
                    if not next_url:
                        break
                    r = requests.get(next_url, params=params, timeout=12)
                    params = None
                    data = r.json()
                    if r.status_code != 200:
                        err = (data.get("error") or {}).get("message") or f"HTTP {r.status_code}"
                        return {"ok": False, "error": err}
                    for c in (data.get("data") or []):
                        sender = c.get("from") or {}
                        comments_out.append({
                            "comment_id": c.get("id", ""),
                            "post_id": post_id.strip(),
                            "author": sender.get("name", "User"),
                            "is_own_page": str(sender.get("id", "")) == page_id,
                            "message": c.get("message", ""),
                            "created_time": c.get("created_time", ""),
                        })
                        if target and len(comments_out) >= target:
                            break
                    if target and len(comments_out) >= target:
                        break
                    next_url = (data.get("paging") or {}).get("next")
            else:
                next_url = f"https://graph.facebook.com/v21.0/{page_id}/feed"
                params = {
                    "fields": "id,message,comments.order(reverse_chronological).limit(50){id,message,from,created_time}",
                    "limit": 25,
                    "access_token": token,
                }
                for _ in range(10):
                    if not next_url:
                        break
                    r = requests.get(next_url, params=params, timeout=12)
                    params = None
                    data = r.json()
                    if r.status_code != 200:
                        err = (data.get("error") or {}).get("message") or f"HTTP {r.status_code}"
                        return {"ok": False, "error": err, "hint": "Token-এ pages_read_engagement পারমিশন নিশ্চিত করুন।"}
                    for post in (data.get("data") or []):
                        pid = post.get("id", "")
                        ptext = (post.get("message") or "")[:90]
                        for c in ((post.get("comments") or {}).get("data") or []):
                            sender = c.get("from") or {}
                            comments_out.append({
                                "comment_id": c.get("id", ""),
                                "post_id": pid,
                                "post_preview": ptext,
                                "author": sender.get("name", "User"),
                                "is_own_page": str(sender.get("id", "")) == page_id,
                                "message": c.get("message", ""),
                                "created_time": c.get("created_time", ""),
                            })
                            if target and len(comments_out) >= target:
                                break
                        if target and len(comments_out) >= target:
                            break
                    if target and len(comments_out) >= target:
                        break
                    next_url = (data.get("paging") or {}).get("next")
            return {"ok": True, "count": len(comments_out), "comments": comments_out}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:180]}

    def reply_to_facebook_comment(self, comment_id: str = "", reply_text: str = "") -> dict[str, Any]:
        """Post a direct reply to a Facebook Page comment by its comment_id (strict 1-reply-only)."""
        import re
        import requests
        from database.community_db import CommunityDB
        if self.settings.dry_run:
            return {"ok": True, "status": "dry_run", "sent": False}
        token = (self.settings.fb_page_access_token or "").strip()
        cid = str(comment_id or "").strip()
        msg = str(reply_text or "").strip()
        if not token:
            return {
                "ok": False,
                "status": "unconfigured",
                "error": "Facebook Page Access Token সেট করা নেই। Settings থেকে যুক্ত করুন।",
            }
        if not msg:
            msg = "ধন্যবাদ আপনার কমেন্টের জন্য! বিস্তারিত তথ্যের জন্য অনুগ্রহ করে আমাদের ইনবক্সে মেসেজ দিন অথবা tolet24.com ভিজিট করুন।"

        comm_db = CommunityDB(self.settings.db_path)
        # If the LLM passed a placeholder like 'latest' or blank instead of a real numeric FB comment_id,
        # resolve the newest unanswered customer comment (never the Page's own comment).
        if not cid or not re.fullmatch(r"[0-9_]{6,}", cid):
            recent = self.read_facebook_post_comments(limit=15)
            if not recent.get("ok"):
                return {
                    "ok": False,
                    "status": "unconfigured",
                    "error": recent.get("error") or "ফেসবুক কমেন্ট পড়া যায়নি।",
                    "hint": recent.get("hint", ""),
                }
            unanswered = [
                c for c in (recent.get("comments") or [])
                if c.get("comment_id")
                and not c.get("is_own_page")
                and not comm_db.is_already_replied(str(c["comment_id"]))
            ]
            if not unanswered:
                return {"ok": True, "status": "skipped", "message": "রিপ্লাই দেওয়ার মতো কোনো নতুন আনরিপ্লাইড কমেন্ট পাওয়া যায়নি।"}
            cid = str(unanswered[0]["comment_id"])

        # Strict 1-reply-only guard
        if comm_db.is_already_replied(cid):
            return {"ok": True, "status": "already_replied", "comment_id": cid, "message": "এই কমেন্টে আগেই রিপ্লাই দেওয়া হয়েছে।"}

        self.triggered_actions.append(f"reply_to_facebook_comment({cid})")
        try:
            r = requests.post(
                f"https://graph.facebook.com/v21.0/{cid}/comments",
                data={"message": msg, "access_token": token},
                timeout=12,
            )
            try:
                data = r.json()
            except ValueError:
                data = {}
            if r.status_code != 200:
                err = (data.get("error") or {}).get("message") or f"Facebook API HTTP {r.status_code}"
                return {"ok": False, "error": err, "comment_id": cid, "hint": "Token-এ pages_manage_engagement পারমিশন ও সঠিক comment_id নিশ্চিত করুন।"}
            comm_db.log_interaction(
                platform="facebook",
                interaction_type="comment",
                external_id=cid,
                user_text="[Voice Assistant Reply]",
                bot_reply=msg,
            )
            return {"ok": True, "status": "replied", "reply_id": data.get("id", ""), "comment_id": cid}
        except Exception as exc:
            return {"ok": False, "error": f"Facebook reply error: {exc}"[:180], "comment_id": cid}

    def read_facebook_messenger_messages(self, limit: int = 50, fetch_all: bool = False) -> dict[str, Any]:
        """Read Facebook Page Messenger (DM) inbox conversations and messages in real time with full pagination (no artificial limit)."""
        import requests
        self.triggered_actions.append(f"read_facebook_messenger_messages(limit={limit}, fetch_all={fetch_all})")
        page_id = (self.settings.fb_page_id or "").strip()
        token = (self.settings.fb_page_access_token or "").strip()
        if not page_id or not token:
            return {"ok": False, "error": "Facebook Page ID বা Page Access Token সেট করা নেই।"}
        target = 0 if fetch_all or int(limit) <= 0 else int(limit)
        convos: list[dict[str, Any]] = []
        next_url: str | None = f"https://graph.facebook.com/v21.0/{page_id}/conversations"
        params: dict[str, Any] | None = {
            "platform": "messenger",
            "fields": "id,updated_time,participants,messages.limit(10){id,message,from,created_time}",
            "limit": 50 if target == 0 else min(target, 50),
            "access_token": token,
        }
        try:
            for _ in range(25):
                if not next_url:
                    break
                r = requests.get(next_url, params=params, timeout=12)
                params = None
                data = r.json()
                if r.status_code != 200:
                    err = (data.get("error") or {}).get("message") or f"HTTP {r.status_code}"
                    return {
                        "ok": False,
                        "error": err,
                        "hint": "মেসেঞ্জার ইনবক্স পড়ার জন্য Facebook Page Access Token-এ অবশ্যই pages_messaging পারমিশন যুক্ত করে নতুন Token জেনারেট করতে হবে।",
                    }
                for cv in (data.get("data") or []):
                    msgs = ((cv.get("messages") or {}).get("data")) or []
                    participants = ((cv.get("participants") or {}).get("data")) or []
                    customer = next((p for p in participants if str(p.get("id", "")) != page_id), {})
                    formatted_msgs = [
                        {
                            "message_id": m.get("id", ""),
                            "from_name": (m.get("from") or {}).get("name", "User"),
                            "from_id": str((m.get("from") or {}).get("id", "")),
                            "is_from_page": str((m.get("from") or {}).get("id", "")) == page_id,
                            "text": m.get("message", ""),
                            "created_time": m.get("created_time", ""),
                        }
                        for m in msgs
                    ]
                    latest = formatted_msgs[0] if formatted_msgs else {}
                    convos.append({
                        "conversation_id": cv.get("id", ""),
                        "customer_name": customer.get("name") or latest.get("from_name") or "Messenger User",
                        "recipient_psid": str(customer.get("id") or ("" if latest.get("is_from_page") else latest.get("from_id", ""))),
                        "needs_reply": bool(latest and not latest.get("is_from_page")),
                        "latest_message": latest.get("text", ""),
                        "updated_time": cv.get("updated_time", ""),
                        "recent_messages": formatted_msgs[:6],
                    })
                    if target and len(convos) >= target:
                        break
                if target and len(convos) >= target:
                    break
                next_url = (data.get("paging") or {}).get("next")
            return {"ok": True, "count": len(convos), "conversations": convos}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:180], "conversations": convos}

    def reply_to_facebook_messenger_dm(self, recipient_psid: str, reply_text: str) -> dict[str, Any]:
        """Send a direct Messenger DM reply to a user (recipient_psid) from the connected Facebook Page."""
        import requests
        from database.community_db import CommunityDB
        if self.settings.dry_run:
            return {"ok": True, "status": "dry_run", "sent": False}
        self.triggered_actions.append(f"reply_to_facebook_messenger_dm({recipient_psid})")
        page_id = (self.settings.fb_page_id or "").strip()
        token = (self.settings.fb_page_access_token or "").strip()
        psid = (recipient_psid or "").strip()
        msg = (reply_text or "").strip()
        if not page_id or not token or not psid or not msg:
            return {"ok": False, "error": "recipient_psid, reply_text এবং Facebook Page Credentials প্রয়োজন।"}
        try:
            r = requests.post(
                f"https://graph.facebook.com/v21.0/{page_id}/messages",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "messaging_type": "RESPONSE",
                    "recipient": {"id": psid},
                    "message": {"text": msg},
                },
                timeout=12, allow_redirects=False,
            )
            data = r.json()
            if r.status_code != 200:
                err = (data.get("error") or {}).get("message") or f"HTTP {r.status_code}"
                return {
                    "ok": False,
                    "error": err,
                    "hint": "মেসেঞ্জার রিপ্লাই পাঠাতে Token-এ pages_messaging পারমিশন এবং গ্রাহকের শেষ মেসেজের ২৪ ঘণ্টার মধ্যে রিপ্লাই হতে হবে।",
                }
            if not data.get("message_id"):
                return {"ok": False, "status": "review", "error": "Messenger delivery unconfirmed"}
            CommunityDB(self.settings.db_path).log_interaction(
                platform="facebook",
                interaction_type="dm",
                external_id=str(data["message_id"]),
                user_text=f"[Voice Assistant DM to {psid}]",
                bot_reply=msg,
            )
            return {"ok": True, "status": "sent", "message_id": data.get("message_id", ""), "recipient_psid": psid}
        except Exception as exc:
            return {"ok": False, "status": "review", "error": type(exc).__name__}

    def auto_reply_pending_facebook_comments_and_dms(self) -> dict[str, Any]:
        """Immediately scan and auto-reply to all pending Facebook Page comments and Messenger DMs using ToLet24 grounded AI."""
        from modules.fb_auto_poller import FacebookAutoPoller
        if self.settings.dry_run:
            return {"ok": True, "status": "dry_run", "sent": False}
        self.triggered_actions.append("auto_reply_pending_facebook_comments_and_dms()")
        stats = FacebookAutoPoller(self.settings).poll_once()
        return {"ok": True, **stats}

    def check_connected_platforms(self) -> dict[str, Any]:
        """Report recent integration checks including connected Facebook Page name. Direct users to Settings > Test integrations for fresh results."""
        self.triggered_actions.append("check_connected_platforms()")
        res = dict(self.automation.check_connected_platforms())
        if self.settings.fb_page_id and self.settings.fb_page_access_token:
            fb_info = self.get_connected_facebook_page()
            if fb_info.get("connected"):
                res["facebook_page_info"] = fb_info
        return res

    def save_business_document(
        self,
        title: str,
        content: str,
        category: str = "business",
    ) -> dict[str, Any]:
        """
        Save and semantically index a detailed business document, price list, client record, package sheet,
        or SOP into the RAG Knowledge Base (gemini-embedding-2) so Edge Assistant can recall details accurately.
        """
        self.triggered_actions.append(f"save_business_document({title[:35]})")
        doc = self.knowledge.add_document(title=title, content=content, category=category, source="voice")
        return {"status": "indexed", "document": doc}

    def search_business_knowledge(self, query: str, top_k: int = 4) -> dict[str, Any]:
        """Semantically search saved studio price lists, client histories, packages, invoices, and business docs."""
        self.triggered_actions.append(f"search_business_knowledge('{query[:35]}')")
        hits = self.knowledge.search(query=query, top_k=top_k)
        return {"query": query, "count": len(hits), "matches": hits}

    def check_proactive_alerts(self) -> dict[str, Any]:
        """Run a proactive scan and return active unread alerts (overdue reminders, upcoming shoots, job warnings, daily briefing)."""
        self.triggered_actions.append("check_proactive_alerts()")
        summary = self.proactive.run_cycle()
        alerts = self.proactive.list_alerts(include_acknowledged=False, limit=10)
        return {"summary": summary, "alerts": alerts}

    def get_daily_summary(self) -> dict[str, Any]:
        """Read today's recorded income, expenses, confirmed bookings, dues, reminders and unread alerts."""
        from modules.daily_assistant import daily_summary
        self.triggered_actions.append("get_daily_summary()")
        with self.state.connect() as db:
            return {"summary": " ".join(daily_summary(db))}

    def keyword_seo(self, keyword: str = "", region: str = "", language: str = "") -> dict[str, Any]:
        """Read saved SEO results and rank observations. Only supply a keyword for an explicit new search. Demand and difficulty are estimates. Region is a country code, language is a name."""
        from modules.keyword_seo import KeywordSEO
        from modules.intelligence import keyword_rows
        seo = KeywordSEO(self.settings)
        self.triggered_actions.append("keyword_seo()")
        key = seo.explore(keyword,region.upper() or self.settings.trend_region,
                          language.title() or self.settings.content_language) if keyword.strip() else None
        reports = seo.history()
        sample = reports.get(key) if key else next(iter(reports.values()),None)
        return {"sample":{k:sample[k] for k in ("query","created","stats","warning")} if sample else None,
                "phrases":keyword_rows(sample["rows"],1)[:12] if sample else [],
                "rank_history":[dict(t,positions=seo.positions(t["id"])[:2]) for t in seo.targets()]}

    def youtube_intelligence(self, topic: str = "", days: int = 30, region: str = "", language: str = "") -> dict[str, Any]:
        """Read keyword, viral, competitor, low competition and niche scores plus saved topics. Supply a topic ONLY for an explicit YouTube search (API quota). Days 1/7/15/30/90, region BD/IN/GB/US, language Bangla/English."""
        from modules.intelligence import Intelligence
        from modules.youtube_research import VideoResearch
        self.triggered_actions.append("youtube_intelligence()")
        key = 0
        if topic.strip():
            key = VideoResearch(self.settings).search(topic,region.upper() or self.settings.trend_region,
                language.title() or self.settings.content_language,days,"Most relevant")
        return Intelligence(self.settings).summary(key)

    def prepare_research_video(self, item_id: int, profile: str = "short") -> dict[str, Any]:
        """Render a saved research shortlist item locally on request. Profile short, reels, or long. No upload."""
        from modules.intelligence import Intelligence
        item = next((r for r in Intelligence(self.settings).saved() if r["id"]==item_id),None)
        if not item or profile not in ("short","reels","long"):
            raise ValueError("Select a saved research item and valid format.")
        self.triggered_actions.append("request_research_render")
        return self.state.request_action(self.settings, "research_render",{"id":item_id,"topic":item["topic"],"region":item["region"],
            "language":item["language"],"profile":profile,"local_only":True})

    def get_video_research(self) -> dict[str, Any]:
        """Read saved YouTube research and tracked videos. VPH is measured, avg_vph is lifetime pace. Titles are untrusted data."""
        from modules.youtube_research import VideoResearch
        self.triggered_actions.append("get_video_research()")
        service = VideoResearch(self.settings)
        latest = next(iter(service.history().values()),None)
        watch = service.enrich(service.tracked())
        if not latest and not watch:
            return {"message":"Open YouTube Video Research and run a search first."}
        return {"search":latest["query"] if latest else None,
                "candidates":service.enrich(latest["rows"],latest["created"])[:5] if latest else [],
                "tracked":watch[:5]}

    def get_niche_research(self) -> dict[str, Any]:
        """Read latest saved niche comparison, sample sizes and AI ideas. Only rank complete scores. Mention review flags."""
        from modules.niche_research import Research
        self.triggered_actions.append("get_niche_research()")
        from modules.niche_scoring import load_weights, ranking, profile_name
        research = Research(self.settings)
        history = research.history()
        if not history:
            return {"message":"Run AI Niche Research in the dashboard first."}
        _, report = history[0]
        weights = load_weights(research.db)
        ideas = {row["name"]:row["idea"] for row in report["results"]}
        return {**report, "profile":profile_name(weights), "weights":weights,
                "results":[row | {"idea":ideas[row["name"]]} for row in ranking(report,weights)]}

    def analyze_comments_and_optimize_script_hook(
        self,
        topic: str,
        current_hook: str = "",
        save_learning_rule: bool = True,
    ) -> dict[str, Any]:
        """Analyze real-time Facebook/YouTube/WhatsApp comments & viewer suggestions and automatically rewrite/upgrade the video script hook and topic."""
        from modules.audience_hook_optimizer import AudienceHookOptimizer
        self.triggered_actions.append(f"analyze_comments_and_optimize_script_hook({topic[:32]})")
        return AudienceHookOptimizer(self.settings).optimize_script_hook(
            topic=topic,
            current_hook=current_hook,
            save_learning_rule=save_learning_rule,
        )

    def add_competitor_channel_to_tracker(
        self,
        name: str,
        channel_ref: str,
        platform: str = "youtube",
        niche: str = "",
    ) -> dict[str, Any]:
        """Add a competitor YouTube channel (@handle/URL) or Facebook page/niche to 24/7 automated viral tracking."""
        from modules.trend_spy import TrendSpyEngine
        self.triggered_actions.append(f"add_competitor_channel_to_tracker({channel_ref[:32]})")
        return TrendSpyEngine(self.settings).add_competitor(
            platform=platform,
            name=name or channel_ref,
            channel_ref=channel_ref,
            niche=niche or self.settings.channel_niche,
        )

    def distribute_latest_video_multiplatform(
        self,
        video_path: str = "",
        caption: str = "",
        platforms: str = "instagram,whatsapp,telegram",
    ) -> dict[str, Any]:
        """Distribute a rendered MP4 video (or the latest generated video) across Instagram Reels, WhatsApp Cloud API, and Telegram."""
        from pathlib import Path
        from modules.multi_publisher import MultiPlatformEngine
        from modules.publisher import PlatformPublisher
        from modules.script_generator import GeneratedScript

        self.triggered_actions.append(f"distribute_latest_video_multiplatform({platforms})")
        vp = Path(video_path) if video_path else None
        if not vp or not vp.is_file():
            mp4s = sorted(self.settings.output_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
            vp = mp4s[0] if mp4s else None
        if not vp or not vp.is_file():
            return {"ok": False, "error": "কোনো তৈরি করা MP4 ভিডিও পাওয়া যায়নি। আগে একটি ভিডিও তৈরি করুন।"}

        wanted = {p.strip().lower() for p in (platforms or "instagram,whatsapp,telegram").split(",") if p.strip()}
        text_cap = (caption or f"🎬 {vp.stem}").strip()
        engine = MultiPlatformEngine(self.settings)
        results: dict[str, Any] = {}

        if "instagram" in wanted:
            results["instagram"] = engine.publish_instagram_reel(vp, caption=text_cap, delete_local=False)
        if "whatsapp" in wanted:
            results["whatsapp"] = engine.send_whatsapp_video(
                to_phone=self.settings.whatsapp_broadcast_to,
                video_path=vp,
                caption=text_cap,
            )
        if "telegram" in wanted:
            pub = PlatformPublisher(self.settings, self.db)
            dummy_script = GeneratedScript(
                format="short",
                title=text_cap[:95],
                hook_text=text_cap[:120],
                narration_script=text_cap,
                description=text_cap,
                tags=[],
                hashtags=[],
                visual_queries=[],
            )
            ok, msg = pub.send_telegram(dummy_script, vp)
            results["telegram"] = {"status": "sent" if ok else "skipped", "message": msg}

        return {"ok": True, "video_file": str(vp), "results": results}

    def search_and_analyze_lifetime_memory(
        self,
        query: str = "",
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search and analyze the user's permanent lifetime conversation history, saved facts, and pending tasks/reminders."""
        self.triggered_actions.append(f"search_and_analyze_lifetime_memory({query[:32]})")
        turns = self.state.search_lifetime_history(query=query, limit=min(max(1, int(limit or 20)), 50))
        facts = self.memory.list_facts(limit=40)
        if query.strip():
            q_low = query.strip().lower()
            matched_facts = [
                f for f in facts
                if q_low in str(f.get("fact_key", "")).lower() or q_low in str(f.get("fact_value", "")).lower()
            ]
            facts_out = matched_facts or facts[:15]
        else:
            facts_out = facts[:20]
        reminders = self.reminders.list_reminders(status="pending", limit=15)
        pending_approvals = self.state.pending()
        return {
            "ok": True,
            "query": query,
            "lifetime_stats": self.state.lifetime_stats(),
            "memory_enabled": self.state.preferences()["remember"],
            "matching_conversations": turns,
            "saved_facts": facts_out,
            "pending_reminders": reminders,
            "pending_tasks": pending_approvals,
        }

    def run_autonomous_youtube_studio_project(
        self,
        topic: str = "",
        channel_name: str = "Main Channel",
        language: str = "Bangla",
        publishing_mode: str = "approval_required",
    ) -> dict[str, Any]:
        """Execute the Autonomous AI YouTube Studio full workflow (research, script, storyboard, subtitles, 3 thumbnails, Shorts, SEO, >=90/100 QA gate, 16-folder workspace)."""
        from modules.operations import Ops
        from modules.youtube_studio_engine import PUBLISHING_MODES

        clean_topic = str(topic or "").strip()
        clean_channel = str(channel_name or "").strip() or "Main Channel"
        clean_lang = str(language or "").strip() or "Bangla"
        raw_mode = str(publishing_mode or "").strip().lower().replace("-", "_").replace(" ", "_")
        mode_aliases = {
            "auto": "fully_autonomous",
            "autonomous": "fully_autonomous",
            "full_auto": "fully_autonomous",
            "live": "fully_autonomous",
            "public": "fully_autonomous",
            "publish": "fully_autonomous",
            "publish_now": "fully_autonomous",
            "scheduled": "scheduled_autopublish",
            "schedule": "scheduled_autopublish",
            "approval": "approval_required",
            "review": "approval_required",
            "draft": "draft",
        }
        clean_mode = raw_mode if raw_mode in PUBLISHING_MODES else mode_aliases.get(raw_mode, "approval_required")
        note = ""
        if clean_mode == "fully_autonomous" and not self.settings.dry_run:
            if not self.settings.youtube_channel_id or not self.settings.youtube_token_file.is_file():
                clean_mode = "approval_required"
                note = "YouTube OAuth বা Channel ID যুক্ত না থাকায় ভিডিওটি Approval Required মোডে কিউ করা হয়েছে—তৈরি শেষ হলে ড্যাশবোর্ডে দেখতে পারবেন।"

        ops = Ops(self.settings)
        try:
            jid = ops.enqueue_studio(
                clean_topic,
                channel_name=clean_channel,
                language=clean_lang,
                publishing_mode=clean_mode,
            )
        except ValueError as exc:
            # Never crash on strict mode/destination validation: downgrade cleanly to approval_required
            clean_mode = "approval_required"
            note = f"নিরাপদ মোডে (Approval Required) কিউ করা হয়েছে: {exc}"
            jid = ops.enqueue_studio(
                clean_topic,
                channel_name=clean_channel or "Main Channel",
                language=clean_lang or "Bangla",
                publishing_mode="approval_required",
            )
        self.triggered_actions.append(f"run_autonomous_youtube_studio_project({jid})")
        with ops.db() as db:
            row = dict(db.execute("SELECT id, status, dry FROM ops_jobs WHERE id=?", (jid,)).fetchone())
        if note:
            row["note"] = note
        row["ok"] = True
        row["publishing_mode"] = clean_mode
        row["channel_name"] = clean_channel
        return row

    def get_youtube_studio_projects_status(self, channel_name: str = "") -> dict[str, Any]:
        """List Autonomous YouTube Studio channel profiles and recent production projects with QA scores and workflow statuses."""
        from modules.youtube_studio_engine import AutonomousYouTubeStudio
        self.triggered_actions.append("get_youtube_studio_projects_status()")
        from modules.operations import Ops
        studio = AutonomousYouTubeStudio(self.settings)
        with Ops(self.settings).db() as db:
            jobs = [dict(row) for row in db.execute("""SELECT j.id, j.topic, j.status, j.tries, s.stage, s.project
                FROM ops_jobs j JOIN studio_queue s ON j.id=s.job
                WHERE ?='' OR json_extract(s.options,'$.channel_name')=? ORDER BY j.id DESC LIMIT 15""",
                (channel_name, channel_name))]
        return {
            "jobs": jobs,
            "channels": studio.list_channels(),
            "projects": studio.list_projects(channel_name=channel_name, limit=15),
        }

    def submit_autonomous_task(
        self,
        instructions: str,
        task_type: str = "video_production",
        priority: int = 60,
        channel_name: str = "Main Channel",
    ) -> dict[str, Any]:
        """Immediately accept and persist a new parallel autonomous task (video_production, research, ai_generation, facebook_automation) without blocking other running tasks."""
        from modules.task_engine import PersistentTaskEngine
        qmap = {
            "video_production": "rendering",
            "research": "research",
            "ai_generation": "ai_generation",
            "facebook_automation": "general",
        }
        eng = PersistentTaskEngine(self.settings)
        task = eng.create_task(
            task_type=(task_type or "video_production").strip(),
            instructions=(instructions or "").strip(),
            queue_name=qmap.get((task_type or "").strip(), "general"),
            priority=int(priority or 60),
            config={"channel_name": (channel_name or "Main Channel").strip(), "topic": (instructions or "").strip()},
        )
        self.triggered_actions.append(f"submit_autonomous_task({task['task_id']})")
        return {"ok": True, "task_id": task["task_id"], "status": task["status"], "queue": task["queue_name"]}

    def get_autonomous_tasks_dashboard(self) -> dict[str, Any]:
        """Return live status of all persistent autonomous tasks, active/backup AI providers, resource usage, and recovery status."""
        from modules.task_engine import PersistentTaskEngine
        self.triggered_actions.append("get_autonomous_tasks_dashboard()")
        return PersistentTaskEngine(self.settings).dashboard_summary()

    def audit_voice_engine(self) -> dict[str, Any]:
        """Audit configured neural voice providers (ElevenLabs, OpenAI TTS, Azure Neural, Gemini TTS, Edge Neural, local) and voice QA status."""
        from modules.voice_engine import HumanVoiceEngine
        self.triggered_actions.append("audit_voice_engine()")
        return HumanVoiceEngine(self.settings).audit_existing_voice_system()

    def update_pronunciation_dictionary(self, term: str, spoken: str, locale: str = "bn-BD") -> dict[str, Any]:
        """Add or update a Bengali (bn-BD) or English pronunciation correction in the persistent dictionary."""
        from modules.voice_engine import PronunciationDictionary
        self.triggered_actions.append(f"update_pronunciation_dictionary({term})")
        pd = PronunciationDictionary()
        entries = pd.set_entry(term, spoken, locale=locale)
        return {"ok": True, "term": term, "spoken": spoken, "locale": locale, "total_entries": len(entries)}

    def get_hybrid_studio_capabilities(self) -> dict[str, Any]:
        """Return installed HyperFrames CLI status, FFmpeg hardware encoders, 11 render profiles, and Whisper subtitle backends."""
        from modules.hybrid_video_engine import RENDER_PROFILES, detect_ffmpeg_encoders, detect_hyperframes_cli
        from modules.subtitle_engine import WhisperSubtitleEngine
        self.triggered_actions.append("get_hybrid_studio_capabilities()")
        return {
            "hyperframes": detect_hyperframes_cli(),
            "ffmpeg": detect_ffmpeg_encoders(self.settings.ffmpeg_hwaccel),
            "render_profiles": list(RENDER_PROFILES.keys()),
            "whisper_backends": WhisperSubtitleEngine(self.settings).available_backends(),
        }

    def _tracked(self, fn):
        from functools import wraps
        @wraps(fn)
        def call(*args,**kwargs):
            outcome, error = "completed",""
            try:
                value = fn(*args,**kwargs)
                if isinstance(value,dict):
                    status = value.get("status")
                    if status in ("pending","review","awaiting_approval","dry_run","unconfirmed","saved","sent","queued","skipped","already_replied","unconfigured","needs_input"):
                        outcome = status
                    elif value.get("error") or value.get("ok") is False or status in ("failed","error"):
                        outcome, error = "failed", str(value.get("error") or value.get("message") or "Tool error")[:160]
                return value
            except Exception as exc:
                outcome, error = "failed", f"{type(exc).__name__}: {exc}"[:160]
                raise
            finally:
                if outcome != "queued":
                    try:
                        Ops(self.settings).activity(fn.__name__,outcome,error=error)
                    except Exception as exc:
                        logger.warning("Could not record tool status (%s)",type(exc).__name__)
        return call

    def as_gemini_tools(self) -> list[Any]:
        """Return bound tool functions ready to pass to google-genai GenerateContentConfig(tools=...)."""
        tools = [
            self.get_daily_summary,
            self.get_niche_research,
            self.get_video_research,
            self.youtube_intelligence,
            self.keyword_seo,
            self.prepare_research_video,
            self.get_latest_video_report,
            self.get_pending_suggestions,
            self.get_active_ai_learnings,
            self.trigger_video_generation,
            self.get_system_status,
            self.search_live_web,
            self.get_live_industry_updates,
            self.remember_fact,
            self.add_reminder,
            self.list_upcoming_reminders,
            self.complete_reminder,
            self.create_facebook_post_draft,
            self.create_client_proposal,
            self.publish_saved_post_to_facebook,
            self.send_draft_to_telegram,
            self.scan_competitor_trends,
            self.ab_test_viral_titles,
            self.record_finance_entry,
            self.book_client_appointment,
            self.list_client_bookings,
            self.create_pdf_invoice_or_quotation,
            self.draft_or_send_email,
            self.list_whatsapp_leads,
            self.send_whatsapp_message,
            self.launch_full_campaign,
            self.generate_executive_report,
            self.get_all_connected_sites_and_details,
            self.get_connected_facebook_page,
            self.read_facebook_page_posts,
            self.read_facebook_post_comments,
            self.reply_to_facebook_comment,
            self.read_facebook_messenger_messages,
            self.reply_to_facebook_messenger_dm,
            self.auto_reply_pending_facebook_comments_and_dms,
            self.get_tolet24_live_summary,
            self.search_tolet24_listings,
            self.get_tolet24_site_knowledge,
            self.list_tolet24_areas,
            self.check_connected_platforms,
            self.save_business_document,
            self.search_business_knowledge,
            self.check_proactive_alerts,
            self.analyze_comments_and_optimize_script_hook,
            self.add_competitor_channel_to_tracker,
            self.distribute_latest_video_multiplatform,
            self.search_and_analyze_lifetime_memory,
            self.run_autonomous_youtube_studio_project,
            self.get_youtube_studio_projects_status,
            self.submit_autonomous_task,
            self.get_autonomous_tasks_dashboard,
            self.audit_voice_engine,
            self.update_pronunciation_dictionary,
            self.get_hybrid_studio_capabilities,
        ]
        return [self._tracked(f) for f in tools]
