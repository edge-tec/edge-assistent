"""Multi-Platform Auto-Publisher (Instagram Reels + TikTok) & WhatsApp Business AI Auto-Reply / Lead Capture."""

from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from urllib.parse import quote
from modules.output_media import output_video

import requests
from pydantic import BaseModel

from config.settings import Settings
from database.community_db import CommunityDB
from modules.gemini_client import GeminiBrain
from modules.memory_store import AssistantMemoryStore
from modules.video_folder import cleanup_published_video

logger = logging.getLogger("modules.multi_publisher")

META_GRAPH = "https://graph.facebook.com/v21.0"
TIKTOK_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"


class WhatsAppAIResponse(BaseModel):
    should_reply: bool
    reply_text: str
    is_lead: bool
    interested_service: str
    lead_summary: str


class MultiPlatformEngine:
    """Handles live Instagram Reels publishing, TikTok Direct Upload, and WhatsApp Business AI Lead Capture."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.comm_db = CommunityDB(self.db_path)
        self.memory = AssistantMemoryStore(self.db_path)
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
                CREATE TABLE IF NOT EXISTS whatsapp_leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone TEXT NOT NULL,
                    sender_name TEXT NOT NULL DEFAULT '',
                    last_message TEXT NOT NULL DEFAULT '',
                    interested_service TEXT NOT NULL DEFAULT '',
                    lead_summary TEXT NOT NULL DEFAULT '',
                    bot_reply TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'new',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS multi_platform_posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    platform TEXT NOT NULL,
                    video_file TEXT NOT NULL,
                    caption TEXT NOT NULL DEFAULT '',
                    external_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'published',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )

    def _record_post(self, platform: str, video_file: str, caption: str, external_id: str, status: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO multi_platform_posts (platform, video_file, caption, external_id, status)
                VALUES (?, ?, ?, ?, ?)
                """,
                (platform, video_file, caption, external_id, status),
            )

    def list_posts(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM multi_platform_posts ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ==========================================================================
    # 1. Instagram Reels Auto-Publisher (Official Meta Graph API v21.0)
    # ==========================================================================
    def publish_instagram_reel(
        self,
        video_path: str | Path,
        caption: str,
        public_video_url: str = "",
        share_to_feed: bool = True,
        delete_local: bool = True,
    ) -> dict[str, Any]:
        """
        Publish a 9:16 MP4 video as an Instagram Reel via Meta Graph API v21.0.
        Requires IG_BUSINESS_ACCOUNT_ID, FB_PAGE_ACCESS_TOKEN, and either public_video_url or PUBLIC_BASE_URL.
        """
        if self.settings.dry_run:
            return {"status": "dry_run", "message": "DRY_RUN enabled. Nothing was sent."}
        ig_id = self.settings.ig_business_account_id
        token = self.settings.fb_page_access_token
        if not ig_id or not token:
            return {
                "status": "missing_credentials",
                "message": "IG_BUSINESS_ACCOUNT_ID এবং FB_PAGE_ACCESS_TOKEN সেট করা নেই। Settings & Keys ট্যাবে বসান।",
            }

        vp = Path(video_path)
        video_url = public_video_url.strip()
        if not video_url:
            if not self.settings.public_base_url:
                return {
                    "status": "missing_public_url",
                    "message": "Instagram Reels API-এর জন্য PUBLIC_BASE_URL (যেমন https://yourdomain.com) অথবা একটি পাবলিক MP4 URL প্রয়োজন।",
                }
            try:
                relative = output_video(self.settings.output_dir, vp)
            except (ValueError, OSError, RuntimeError):
                return {"status": "error", "message": "Select a video inside the output directory."}
            from modules.access import media_grant
            grant = media_grant(relative.as_posix())
            video_url = f"{self.settings.public_base_url}/media/output/{quote(relative.as_posix())}?grant={grant}"

        try:
            # Step 1: Create Reels container
            create_resp = requests.post(
                f"{META_GRAPH}/{ig_id}/media",
                data={
                    "media_type": "REELS",
                    "video_url": video_url,
                    "caption": caption,
                    "share_to_feed": "true" if share_to_feed else "false",
                    "access_token": token,
                },
                timeout=30,
            )
            create_data = create_resp.json()
            if create_resp.status_code >= 400 or "error" in create_data:
                err = create_data.get("error", {}).get("message") or create_resp.text[:220]
                return {"status": "error", "message": f"Instagram container error: {err}"}

            creation_id = str(create_data.get("id", ""))
            if not creation_id:
                return {"status": "error", "message": "Instagram did not return a creation_id."}

            # Step 2: Poll container processing status (up to 60s)
            for _ in range(12):
                st_resp = requests.get(
                    f"{META_GRAPH}/{creation_id}",
                    params={"fields": "status_code", "access_token": token},
                    timeout=15,
                )
                st_code = (st_resp.json() or {}).get("status_code", "")
                if st_code == "FINISHED":
                    break
                if st_code == "ERROR":
                    return {"status": "error", "message": "Instagram video processing failed (status_code=ERROR)."}
                time.sleep(5)

            # Step 3: Publish Reel
            pub_resp = requests.post(
                f"{META_GRAPH}/{ig_id}/media_publish",
                data={"creation_id": creation_id, "access_token": token},
                timeout=30,
            )
            pub_data = pub_resp.json()
            if pub_resp.status_code >= 400 or "error" in pub_data:
                err = pub_data.get("error", {}).get("message") or pub_resp.text[:220]
                return {"status": "error", "message": f"Instagram publish error: {err}"}

            media_id = str(pub_data.get("id", ""))
            self._record_post("instagram_reels", vp.name, caption, media_id, "published")
            if delete_local:
                cleanup_published_video(vp)
            logger.info("Published Instagram Reel: %s", media_id)
            return {"status": "published", "media_id": media_id, "video_url": video_url, "deleted_local": delete_local}
        except Exception as exc:
            logger.exception("Instagram Reels publish failed: %s", exc)
            return {"status": "error", "message": str(exc)}

    # ==========================================================================
    # 2. TikTok Direct Video Publisher (Official TikTok Content Posting API v2)
    # ==========================================================================
    def publish_tiktok_video(
        self,
        video_path: str | Path,
        caption: str,
        privacy_level: str = "PUBLIC_TO_EVERYONE",
    ) -> dict[str, Any]:
        """Upload & publish an MP4 video directly via TikTok Content Posting API v2 (FILE_UPLOAD)."""
        if self.settings.dry_run:
            return {"status": "dry_run", "message": "DRY_RUN enabled. Nothing was sent."}
        token = self.settings.tiktok_access_token
        if not token:
            return {
                "status": "missing_credentials",
                "message": "TIKTOK_ACCESS_TOKEN সেট করা নেই। Settings & Keys ট্যাবে TikTok OAuth Token বসান।",
            }

        vp = Path(video_path)
        try:
            vp = self.settings.output_dir.resolve() / output_video(self.settings.output_dir, vp)
        except (ValueError, OSError, RuntimeError):
            return {"status": "error", "message": "Select a video inside the output directory."}

        file_bytes = vp.read_bytes()
        file_size = len(file_bytes)
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
        }
        init_payload = {
            "post_info": {
                "title": caption[:2200],
                "privacy_level": privacy_level,
                "disable_duet": False,
                "disable_comment": False,
                "disable_stitch": False,
            },
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": file_size,
                "chunk_size": file_size,
                "total_chunk_count": 1,
            },
        }
        try:
            init_resp = requests.post(TIKTOK_INIT_URL, headers=headers, json=init_payload, timeout=30)
            init_data = init_resp.json()
            err_code = (init_data.get("error") or {}).get("code", "ok")
            if init_resp.status_code >= 400 or (err_code and err_code != "ok"):
                err_msg = (init_data.get("error") or {}).get("message") or init_resp.text[:220]
                return {"status": "error", "message": f"TikTok init error: {err_msg}"}

            data_block = init_data.get("data") or {}
            upload_url = data_block.get("upload_url", "")
            publish_id = str(data_block.get("publish_id", ""))
            if not upload_url:
                return {"status": "error", "message": "TikTok did not return upload_url."}

            put_headers = {
                "Content-Type": "video/mp4",
                "Content-Length": str(file_size),
                "Content-Range": f"bytes 0-{file_size - 1}/{file_size}",
            }
            up_resp = requests.put(upload_url, headers=put_headers, data=file_bytes, timeout=120)
            if up_resp.status_code not in (200, 201, 206):
                return {"status": "error", "message": f"TikTok upload failed (HTTP {up_resp.status_code})."}

            self._record_post("tiktok", vp.name, caption, publish_id, "published")
            cleanup_published_video(vp)
            logger.info("Published TikTok video: %s", publish_id)
            return {"status": "published", "publish_id": publish_id, "deleted_local": True}
        except Exception as exc:
            logger.exception("TikTok publish failed: %s", exc)
            return {"status": "error", "message": str(exc)}

    # ==========================================================================
    # 3. WhatsApp Business Cloud API — AI Auto-Reply & Lead Capture
    # ==========================================================================
    def send_whatsapp_message(self, to_phone: str, text: str) -> dict[str, Any]:
        """Send a WhatsApp message via official Meta WhatsApp Cloud API v21.0."""
        if self.settings.dry_run:
            return {"status": "dry_run", "message": "DRY_RUN enabled. Nothing was sent."}
        phone_id = self.settings.whatsapp_phone_number_id
        token = self.settings.whatsapp_access_token or self.settings.fb_page_access_token
        if not phone_id or not token:
            return {
                "status": "missing_credentials",
                "message": "WHATSAPP_PHONE_NUMBER_ID এবং WHATSAPP_ACCESS_TOKEN সেট করা নেই। Settings & Keys ট্যাবে বসান।",
            }

        clean_phone = "".join(ch for ch in str(to_phone) if ch.isdigit())
        url = f"{META_GRAPH}/{phone_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": clean_phone,
            "type": "text",
            "text": {"body": text[:4096]},
        }
        try:
            resp = requests.post(
                url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=payload,
                timeout=20,
            )
            data = resp.json()
            if resp.status_code >= 400 or "error" in data:
                err = data.get("error", {}).get("message") or resp.text[:220]
                return {"status": "error", "message": f"WhatsApp API error: {err}"}
            return {"status": "sent", "response": data}
        except Exception as exc:
            logger.exception("WhatsApp send failed: %s", exc)
            return {"status": "error", "message": str(exc)}

    def send_whatsapp_video(
        self,
        to_phone: str,
        video_path: str | Path,
        caption: str = "",
        public_video_url: str = "",
    ) -> dict[str, Any]:
        """Deliver a rendered MP4 video to WhatsApp via Cloud API media upload (<=16MB) or link fallback."""
        if self.settings.dry_run:
            return {"status": "dry_run", "message": "DRY_RUN enabled. Nothing was sent."}
        phone_id = self.settings.whatsapp_phone_number_id
        token = self.settings.whatsapp_access_token or self.settings.fb_page_access_token
        clean_phone = "".join(ch for ch in str(to_phone or "") if ch.isdigit())
        if not phone_id or not token or not clean_phone:
            return {
                "status": "missing_credentials",
                "message": "WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_ACCESS_TOKEN এবং প্রাপকের নম্বর (WHATSAPP_BROADCAST_TO) সেট করা নেই।",
            }

        vp = Path(video_path)
        headers = {"Authorization": f"Bearer {token}"}
        try:
            # Direct video upload for files <= 16MB (WhatsApp Cloud API limit)
            if vp.is_file() and vp.stat().st_size <= 16 * 1024 * 1024:
                with vp.open("rb") as fh:
                    up_resp = requests.post(
                        f"{META_GRAPH}/{phone_id}/media",
                        headers=headers,
                        data={"messaging_product": "whatsapp", "type": "video/mp4"},
                        files={"file": (vp.name, fh, "video/mp4")},
                        timeout=90,
                    )
                up_data = up_resp.json()
                media_id = str(up_data.get("id") or "")
                if up_resp.ok and media_id:
                    msg_resp = requests.post(
                        f"{META_GRAPH}/{phone_id}/messages",
                        headers={**headers, "Content-Type": "application/json"},
                        json={
                            "messaging_product": "whatsapp",
                            "to": clean_phone,
                            "type": "video",
                            "video": {"id": media_id, "caption": caption[:1024]},
                        },
                        timeout=30,
                    )
                    msg_data = msg_resp.json()
                    if msg_resp.ok and "error" not in msg_data:
                        self._record_post("whatsapp", vp.name, caption, media_id, "published")
                        return {"status": "sent", "media_id": media_id, "mode": "video_upload"}

            # Fallback: send caption + public link (if PUBLIC_BASE_URL is configured)
            link_url = public_video_url.strip()
            if not link_url and self.settings.public_base_url and vp.is_file():
                try:
                    relative = output_video(self.settings.output_dir, vp)
                    from modules.access import media_grant
                    grant = media_grant(relative.as_posix())
                    link_url = f"{self.settings.public_base_url}/media/output/{quote(relative.as_posix())}?grant={grant}"
                except Exception:
                    link_url = ""
            body = f"{caption[:900]}\n\n🎬 ভিডিও লিংক: {link_url}" if link_url else f"{caption[:950]}\n\n(ফাইল: {vp.name})"
            res = self.send_whatsapp_message(clean_phone, body)
            if res.get("status") == "sent":
                self._record_post("whatsapp", vp.name, caption, "link_message", "published")
            return res
        except Exception as exc:
            logger.exception("WhatsApp video delivery failed: %s", exc)
            return {"status": "error", "message": str(exc)}

    def handle_incoming_whatsapp_message(
        self,
        from_phone: str,
        sender_name: str,
        message_text: str,
        message_id: str,
    ) -> dict[str, Any]:
        """Process an incoming WhatsApp client message: deduplicate, draft studio reply, capture lead, and reply."""
        if not message_text.strip():
            return {"status": "ignored", "reason": "empty"}
        if self.comm_db.is_already_replied(message_id):
            return {"status": "ignored", "reason": "duplicate"}

        memory_block = self.memory.render_for_prompt(limit=25)
        prompt = (
            "You are the professional WhatsApp Business assistant for the user's Photo Studio & Media Business in Bangladesh.\n"
            f"{memory_block}\n\n"
            f"Incoming WhatsApp message from {sender_name or from_phone}:\n"
            f'"{message_text}"\n\n'
            "Instructions:\n"
            "- Reply warmly and concisely in the client's language (natural Bangladeshi Bangla, Banglish, or English).\n"
            "- Use any saved Photo Studio name, address, or package prices from memory above.\n"
            "- If the client asks about booking, pricing, wedding/portrait shoot, video production, or collaboration, "
            "set is_lead=true and capture interested_service + a 1-line lead_summary in Bangla.\n"
            "- Set should_reply=false ONLY for spam or abusive messages."
        )

        brain = GeminiBrain(api_key=self.settings.gemini_api_key, model=self.settings.gemini_model, db_path=self.settings.db_path)
        ai_res = brain.generate_structured(prompt=prompt, schema=WhatsAppAIResponse, temperature=0.5)

        send_res: dict[str, Any] = {"status": "skipped"}
        if ai_res.should_reply and ai_res.reply_text.strip():
            send_res = self.send_whatsapp_message(from_phone, ai_res.reply_text.strip())
            if send_res.get("status") == "sent":
                self.comm_db.log_interaction(
                    platform="whatsapp",
                    interaction_type="dm",
                    external_id=message_id,
                    user_text=message_text,
                    bot_reply=ai_res.reply_text.strip(),
                )

        lead_id = None
        if ai_res.is_lead:
            with self.connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO whatsapp_leads (phone, sender_name, last_message, interested_service, lead_summary, bot_reply, status)
                    VALUES (?, ?, ?, ?, ?, ?, 'new')
                    """,
                    (
                        from_phone,
                        sender_name,
                        message_text,
                        ai_res.interested_service.strip(),
                        ai_res.lead_summary.strip(),
                        ai_res.reply_text.strip(),
                    ),
                )
                lead_id = cur.lastrowid

        return {
            "status": "processed",
            "reply_text": ai_res.reply_text,
            "is_lead": ai_res.is_lead,
            "lead_id": lead_id,
            "send_result": send_res,
        }

    def list_whatsapp_leads(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM whatsapp_leads ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    def update_lead_status(self, lead_id: int, status: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE whatsapp_leads SET status = ? WHERE id = ?", (status.strip().lower(), int(lead_id)))

    def delete_lead(self, lead_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM whatsapp_leads WHERE id = ?", (int(lead_id),))
