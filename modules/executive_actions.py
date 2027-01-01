"""Executive Action Engine: Real Facebook Offer Posts, Client Proposals, FB Publish & Telegram Dispatch."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import requests
from google import genai
from modules.meter import measured
from google.genai import types

from config.settings import Settings
from modules.gemini_client import FALLBACK_MODELS
from modules.memory_store import AssistantMemoryStore

logger = logging.getLogger("modules.executive_actions")
DRAFTS_DIR = Path(__file__).resolve().parent.parent / "drafts"


class ExecutiveActionEngine:
    """Creates, persists, publishes (Facebook Page), and dispatches (Telegram) real business deliverables."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.memory = AssistantMemoryStore(self.db_path)
        self._client = (
            genai.Client(api_key=self.settings.gemini_api_key, http_options={"retry_options": {"attempts": 1}, "timeout": 25_000})
            if self.settings.gemini_api_key
            else None
        )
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
        DRAFTS_DIR.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS executive_deliverables (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'draft',
                    external_url TEXT NOT NULL DEFAULT '',
                    file_path TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )
            cols = [r[1] for r in conn.execute("PRAGMA table_info(executive_deliverables)").fetchall()]
            if "file_path" not in cols:
                conn.execute("ALTER TABLE executive_deliverables ADD COLUMN file_path TEXT NOT NULL DEFAULT ''")

    def _sync_draft_file(self, draft_id: int, action_type: str, title: str, content: str, status: str) -> str:
        """Write/update a clean Markdown file inside drafts/ so every agent draft exists on disk too."""
        DRAFTS_DIR.mkdir(parents=True, exist_ok=True)
        safe_type = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in (action_type or "draft"))
        fpath = DRAFTS_DIR / f"draft_{draft_id:04d}_{safe_type}.md"
        md_text = (
            f"# {title}\n\n"
            f"- **ID:** #{draft_id}\n"
            f"- **Type:** {action_type}\n"
            f"- **Status:** {status}\n\n"
            f"---\n\n"
            f"{content}\n"
        )
        try:
            fpath.write_text(md_text, encoding="utf-8")
            return str(fpath)
        except Exception as exc:
            logger.warning("Failed to write draft file %s: %s", fpath, exc)
            return ""

    def _generate_bangla_copy(self, prompt: str) -> str:
        if not self._client:
            raise ValueError("GEMINI_API_KEY is required to generate executive copy.")

        memory_block = self.memory.render_for_prompt(limit=25)
        full_prompt = f"{memory_block}\n\n{prompt}" if memory_block else prompt
        models = [self.settings.gemini_model] + [m for m in FALLBACK_MODELS if m != self.settings.gemini_model]
        last_err: Exception | None = None

        for model_name in models:
            try:
                think_lvl = "LOW" if any(t in model_name for t in ("3.6-flash", "3.7-flash", "3.8-flash", "-pro")) else "MINIMAL"
                resp = measured(self._client.models.generate_content, _key=self.settings.gemini_api_key, _db_path=self.settings.db_path,
                    model=model_name,
                    contents=full_prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.65,
                        max_output_tokens=700,
                        thinking_config=types.ThinkingConfig(thinking_level=think_lvl),
                    ),
                )
                if resp.text and resp.text.strip():
                    return resp.text.strip()
            except Exception as exc:
                last_err = exc
                if any(c in str(exc) for c in ("404", "NOT_FOUND", "429", "RESOURCE_EXHAUSTED", "INVALID_ARGUMENT")):
                    continue
                break

        raise RuntimeError(f"Executive copy generation failed: {last_err}")

    def _save_deliverable(
        self,
        action_type: str,
        title: str,
        content: str,
        status: str = "draft",
        external_url: str = "",
    ) -> dict[str, Any]:
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO executive_deliverables (action_type, title, content, status, external_url)
                VALUES (?, ?, ?, ?, ?)
                """,
                (action_type, title.strip(), content.strip(), status, external_url),
            )
            did = int(cur.lastrowid)
            fpath = self._sync_draft_file(did, action_type, title.strip(), content.strip(), status)
            if fpath:
                conn.execute("UPDATE executive_deliverables SET file_path = ? WHERE id = ?", (fpath, did))
            row = conn.execute("SELECT * FROM executive_deliverables WHERE id = ?", (did,)).fetchone()
            return dict(row) if row else {
                "id": did,
                "action_type": action_type,
                "title": title,
                "content": content,
                "status": status,
                "external_url": external_url,
                "file_path": fpath,
            }

    def get_deliverable(self, deliverable_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM executive_deliverables WHERE id = ?",
                (int(deliverable_id),),
            ).fetchone()
            return dict(row) if row else None

    def list_deliverables(self, limit: int = 50, action_type: str = "all", query: str = "") -> list[dict[str, Any]]:
        with self.connect() as conn:
            q = (query or "").strip().lower()
            atype = (action_type or "all").strip().lower()
            rows = conn.execute(
                """SELECT * FROM executive_deliverables
                   WHERE (? = 'all' OR lower(action_type) = ?)
                   AND instr(lower(title || ' ' || content), ?) > 0
                   ORDER BY id DESC LIMIT ?""",
                (atype, atype, q, limit),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                # Ensure physical file exists in drafts/ for older rows too
                fp = item.get("file_path") or ""
                if not fp or not Path(fp).exists():
                    fp = self._sync_draft_file(
                        int(item["id"]),
                        item.get("action_type", "draft"),
                        item.get("title", ""),
                        item.get("content", ""),
                        item.get("status", "draft"),
                    )
                    if fp:
                        conn.execute("UPDATE executive_deliverables SET file_path = ? WHERE id = ?", (fp, item["id"]))
                        item["file_path"] = fp
                item["file_name"] = Path(fp).name if fp else ""
                item["word_count"] = len((item.get("content") or "").split())
                item["char_count"] = len(item.get("content") or "")
                out.append(item)
            return out

    def update_deliverable(self, deliverable_id: int, title: str, content: str) -> dict[str, Any]:
        item = self.get_deliverable(deliverable_id)
        if not item:
            raise ValueError(f"Draft #{deliverable_id} not found.")
        clean_title = (title or item["title"]).strip()
        clean_content = (content or "").strip()
        fpath = self._sync_draft_file(
            int(deliverable_id),
            item.get("action_type", "draft"),
            clean_title,
            clean_content,
            item.get("status", "draft"),
        )
        with self.connect() as conn:
            conn.execute(
                "UPDATE executive_deliverables SET title = ?, content = ?, file_path = ? WHERE id = ?",
                (clean_title, clean_content, fpath, int(deliverable_id)),
            )
            row = conn.execute("SELECT * FROM executive_deliverables WHERE id = ?", (int(deliverable_id),)).fetchone()
            return dict(row) if row else {}

    def delete_deliverable(self, deliverable_id: int) -> None:
        item = self.get_deliverable(deliverable_id)
        if item and item.get("file_path"):
            try:
                path = Path(item["file_path"])
                if path.parent.resolve() == DRAFTS_DIR.resolve() and path.match(f"draft_{deliverable_id:04d}_*.md"):
                    path.unlink(missing_ok=True)
            except Exception:
                pass
        with self.connect() as conn:
            conn.execute("DELETE FROM executive_deliverables WHERE id = ?", (int(deliverable_id),))

    def draft_facebook_offer_post(
        self,
        topic: str,
        offer_details: str = "",
        publish_now: bool = False,
    ) -> dict[str, Any]:
        """Generate a high-converting Bangladeshi Bangla Facebook Page post and optionally publish live."""
        prompt = (
            "Write a ready-to-publish, high-converting Facebook Page post in natural Bangladeshi Bangla "
            "(Dhaka business tone) for the user's business / Photo Studio.\n"
            f"Topic: {topic}\n"
            f"Offer / Extra Details: {offer_details or 'Use best relevant offer & CTA'}\n\n"
            "Requirements:\n"
            "- Strong attention-grabbing first line (Hook) with subtle relevant emojis.\n"
            "- Clear value points / package highlights.\n"
            "- Strong Call-To-Action (Inbox / WhatsApp / Call booking).\n"
            "- 5-7 relevant Bangla & English hashtags at the end.\n"
            "- Output ONLY the final Facebook post text ready to publish (no explanation)."
        )
        post_text = self._generate_bangla_copy(prompt)
        saved = self._save_deliverable(
            action_type="facebook_post",
            title=f"FB Post: {topic[:60]}",
            content=post_text,
            status="draft",
        )

        if publish_now:
            pub = self.publish_to_facebook(int(saved["id"]))
            saved["publish_result"] = pub
            if pub.get("status") == "published":
                saved["status"] = "published"
                saved["external_url"] = pub.get("post_url", "")
        return saved

    def draft_client_proposal(
        self,
        client_name: str,
        service_type: str,
        package_or_budget: str = "",
    ) -> dict[str, Any]:
        """Generate a polished Bangladeshi Bangla WhatsApp/Messenger client quotation & proposal."""
        prompt = (
            "Write a warm, executive, ready-to-send client proposal & quotation message in natural "
            "Bangladeshi Bangla (suitable for WhatsApp / Messenger) from the user's Photo Studio / agency.\n"
            f"Client Name: {client_name or 'সম্মানিত ক্লায়েন্ট'}\n"
            f"Service Requested: {service_type}\n"
            f"Package / Budget / Notes: {package_or_budget or 'Standard professional package'}\n\n"
            "Requirements:\n"
            "- Polite greeting using client name.\n"
            "- Clear deliverables list, turnaround time, and pricing/package structure (use saved studio memory if present).\n"
            "- Confident booking confirmation CTA.\n"
            "- Output ONLY the ready-to-send message text (no meta commentary)."
        )
        proposal_text = self._generate_bangla_copy(prompt)
        return self._save_deliverable(
            action_type="client_proposal",
            title=f"Proposal: {client_name or 'Client'} — {service_type[:45]}",
            content=proposal_text,
            status="draft",
        )

    def publish_to_facebook(self, deliverable_id: int) -> dict[str, Any]:
        """Publish a saved deliverable directly to the connected Facebook Page via Meta Graph API v21.0."""
        if self.settings.dry_run:
            return {"status": "dry_run", "message": "DRY_RUN enabled. Nothing was sent."}
        item = self.get_deliverable(deliverable_id)
        if not item:
            raise ValueError(f"Deliverable #{deliverable_id} not found.")

        page_id = (self.settings.fb_page_id or "").strip()
        token = (self.settings.fb_page_access_token or "").strip()
        if not page_id or not token:
            return {
                "status": "missing_credentials",
                "message": "FB_PAGE_ID এবং FB_ACCESS_TOKEN সেট করা নেই। Settings & Keys ট্যাবে Facebook Page Token বসান।",
            }

        url = f"https://graph.facebook.com/v21.0/{page_id}/feed"
        try:
            resp = requests.post(
                url,
                data={"message": item["content"], "access_token": token},
                timeout=20,
            )
            data = resp.json()
            if resp.status_code >= 400 or "error" in data:
                err_msg = data.get("error", {}).get("message") or resp.text[:200]
                return {"status": "error", "message": f"Facebook API error: {err_msg}"}

            post_id = str(data.get("id", ""))
            post_url = f"https://facebook.com/{post_id}" if post_id else ""
            with self.connect() as conn:
                conn.execute(
                    "UPDATE executive_deliverables SET status = 'published', external_url = ? WHERE id = ?",
                    (post_url, int(deliverable_id)),
                )
            logger.info("Published deliverable #%d to Facebook Page: %s", deliverable_id, post_id)
            return {"status": "published", "post_id": post_id, "post_url": post_url}
        except Exception as exc:
            logger.exception("Facebook publish failed: %s", exc)
            return {"status": "error", "message": str(exc)}

    def send_to_telegram(self, deliverable_id: int) -> dict[str, Any]:
        """Send a saved deliverable text directly to the Boss's Telegram chat for 1-tap forwarding."""
        if self.settings.dry_run:
            return {"status": "dry_run", "message": "DRY_RUN enabled. Nothing was sent."}
        item = self.get_deliverable(deliverable_id)
        if not item:
            raise ValueError(f"Deliverable #{deliverable_id} not found.")

        bot_token = (self.settings.telegram_bot_token or "").strip()
        chat_id = (self.settings.telegram_chat_id or "").strip()
        if not bot_token or not chat_id:
            return {
                "status": "missing_credentials",
                "message": "TELEGRAM_BOT_TOKEN এবং TELEGRAM_CHAT_ID সেট করা নেই। Settings & Keys ট্যাবে বসান।",
            }

        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": f"✦ Edge Assistant — {item['title']}\n\n{item['content']}",
        }
        try:
            resp = requests.post(url, json=payload, timeout=15)
            data = resp.json()
            if not data.get("ok"):
                return {"status": "error", "message": str(data.get("description", "Telegram error"))}
            with self.connect() as conn:
                conn.execute(
                    "UPDATE executive_deliverables SET status = 'sent' WHERE id = ? AND status = 'draft'",
                    (int(deliverable_id),),
                )
            return {"status": "sent", "message": "টেলিগ্রামে সফলভাবে পাঠানো হয়েছে।"}
        except Exception as exc:
            logger.warning("Telegram dispatch failed: %s", type(exc).__name__)
            return {"status": "error", "message": "Telegram dispatch failed."}

    def render_for_prompt(self, limit: int = 4) -> str:
        """Compact summary of recent deliverables for live Edge Assistant context."""
        items = self.list_deliverables(limit=limit)
        if not items:
            return "None"
        return "; ".join(f"#{d['id']} [{d['action_type']}|{d['status']}] {d['title']}" for d in items)
