"""Multi-platform publisher for YouTube Data API v3 and Meta Graph API (Facebook Pages & Reels)."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

import requests

from config.settings import Settings
from database.db import VideoBrainDB
from modules.script_generator import GeneratedScript
from modules.video_folder import cleanup_published_video

logger = logging.getLogger(__name__)


class PlatformPublisher:
    """Uploads rendered MP4 videos to YouTube and Facebook, recording platform_video_id in SQLite."""

    def __init__(self, settings: Settings, db: VideoBrainDB) -> None:
        self._settings = settings
        self._db = db

    def destinations(self) -> set[str]:
        """Only destinations with credentials for this publishing run."""
        cfg = self._settings
        targets = set()
        if cfg.youtube_token_file.is_file():
            targets.add("youtube")
        if cfg.fb_page_id and cfg.fb_page_access_token:
            targets.add("facebook")
        if cfg.ig_business_account_id and cfg.fb_page_access_token and cfg.public_base_url:
            targets.add("instagram")
        if cfg.whatsapp_phone_number_id and (cfg.whatsapp_access_token or cfg.fb_page_access_token) and cfg.whatsapp_broadcast_to:
            targets.add("whatsapp")
        if cfg.telegram_bot_token and cfg.telegram_chat_id:
            targets.add("telegram")
        return targets

    def publish_all(self, script: GeneratedScript, topic: str, video_path: Path) -> list[dict[str, Any]]:
        """Publish to YouTube and Facebook (or record DRY_RUN entries when DRY_RUN=true)."""
        published: list[dict[str, Any]] = []

        if self._settings.dry_run:
            dry_id = f"dryrun_{uuid.uuid4().hex[:10]}"
            row_id = self._db.insert_video(
                platform="local",
                platform_video_id=dry_id,
                video_format=script.format,
                topic=topic,
                title=script.title,
                hook_text=script.hook_text,
                file_path=str(video_path),
            )
            logger.info("[DRY_RUN] Skipped live upload. Recorded local video id=%d (%s).", row_id, video_path)
            published.append({"db_id": row_id, "platform": "local", "platform_video_id": dry_id})
            return published

        targets = self.destinations()
        # 1. YouTube Upload
        yt_id = self.upload_youtube(script, video_path)
        if yt_id:
            row_id = self._db.insert_video(
                platform="youtube",
                platform_video_id=yt_id,
                video_format=script.format,
                topic=topic,
                title=script.title,
                hook_text=script.hook_text,
                file_path=str(video_path),
            )
            published.append({"db_id": row_id, "platform": "youtube", "platform_video_id": yt_id})

        # 2. Facebook Page / Reels Upload
        fb_id = self.upload_facebook(script, video_path)
        if fb_id:
            row_id = self._db.insert_video(
                platform="facebook",
                platform_video_id=fb_id,
                video_format=script.format,
                topic=topic,
                title=script.title,
                hook_text=script.hook_text,
                file_path=str(video_path),
            )
            published.append({"db_id": row_id, "platform": "facebook", "platform_video_id": fb_id})

        # 3. Instagram Reels Auto-Upload (for short videos when IG_BUSINESS_ACCOUNT_ID + PUBLIC_BASE_URL are set)
        if "instagram" in targets and script.format == "short":
            try:
                from modules.multi_publisher import MultiPlatformEngine
                ig_caption = f"{script.title}\n\n{script.description[:500]}\n\n{' '.join(script.hashtags[:8])}".strip()
                ig_res = MultiPlatformEngine(self._settings).publish_instagram_reel(
                    video_path=video_path,
                    caption=ig_caption,
                    delete_local=False,
                )
                if ig_res.get("status") == "published":
                    row_id = self._db.insert_video(
                        platform="instagram",
                        platform_video_id=str(ig_res.get("media_id") or ""),
                        video_format=script.format,
                        topic=topic,
                        title=script.title,
                        hook_text=script.hook_text,
                        file_path=str(video_path),
                    )
                    published.append({"db_id": row_id, "platform": "instagram", "platform_video_id": str(ig_res.get("media_id") or "")})
            except Exception as exc:
                logger.warning("Instagram Reels auto-publish skipped: %s", exc)

        # 4. Record local video if no primary social platform succeeded yet
        if not published:
            local_id = f"local_{uuid.uuid4().hex[:10]}"
            row_id = self._db.insert_video(
                platform="local",
                platform_video_id=local_id,
                video_format=script.format,
                topic=topic,
                title=script.title,
                hook_text=script.hook_text,
                file_path=str(video_path),
            )
            published.append({"db_id": row_id, "platform": "local", "platform_video_id": local_id})

        # 5. Automatic WhatsApp Cloud API Delivery (when WHATSAPP_PHONE_NUMBER_ID + WHATSAPP_BROADCAST_TO are set)
        if "whatsapp" in targets:
            try:
                from modules.multi_publisher import MultiPlatformEngine
                wa_caption = f"🎬 {script.title}\n\n{script.description[:400]}\n\n{' '.join(script.hashtags[:6])}".strip()
                wa_res = MultiPlatformEngine(self._settings).send_whatsapp_video(
                    to_phone=self._settings.whatsapp_broadcast_to,
                    video_path=video_path,
                    caption=wa_caption,
                )
                if wa_res.get("status") == "sent":
                    published.append({"platform": "whatsapp", "status": "sent"})
            except Exception as exc:
                logger.warning("WhatsApp auto-delivery failed: %s", exc)

        # 6. Automatic Telegram Bot Delivery (whenever TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID are set)
        tg_ok, tg_msg = self.send_telegram(script, video_path)
        if tg_ok:
            published.append({"platform": "telegram", "status": tg_msg})

        # Keep the retry source and sidecars until every intended upload succeeds.
        delivered = {row["platform"] for row in published}
        missing = targets - delivered
        if missing:
            logger.warning("Keeping local video for review. Unconfirmed: %s", sorted(missing))
        elif targets and delivered & {"youtube", "facebook", "instagram"}:
            cleanup_published_video(video_path, db=self._db)

        return published

    def send_telegram(self, script: GeneratedScript, video_path: Path) -> tuple[bool, str]:
        """Automatically send rendered MP4 + SEO caption to Telegram when configured."""
        token = self._settings.telegram_bot_token
        chat_id = self._settings.telegram_chat_id
        if not token or not chat_id or not video_path.exists():
            return False, "Telegram not configured."

        hashtags = " ".join(script.hashtags[:6])
        caption = f"🎬 {script.title}\n\n{script.description[:400]}"
        if hashtags:
            caption = f"{caption}\n\n{hashtags}"
        caption = caption[:1020]

        max_bytes = 49 * 1024 * 1024
        base_url = f"https://api.telegram.org/bot{token}"
        try:
            if video_path.stat().st_size <= max_bytes:
                with video_path.open("rb") as vf:
                    resp = requests.post(
                        f"{base_url}/sendVideo",
                        data={"chat_id": chat_id, "caption": caption, "supports_streaming": "true"},
                        files={"video": (video_path.name, vf, "video/mp4")},
                        timeout=120,
                    )
                resp.raise_for_status()
                if resp.json().get("ok") is not True:
                    return False, "Telegram did not confirm video delivery."
                logger.info("Sent video '%s' to Telegram chat %s.", video_path.name, chat_id)
                return True, f"Sent '{video_path.name}' to Telegram."

            resp = requests.post(
                f"{base_url}/sendMessage",
                json={"chat_id": chat_id, "text": f"{caption}\n\nSaved on server: {video_path}"},
                timeout=30,
            )
            resp.raise_for_status()
            return False, "Telegram received a notification only. Video retained locally."
        except Exception as exc:
            logger.warning("Telegram auto-delivery failed: %s", exc)
            return False, str(exc)

    def upload_youtube(self, script: GeneratedScript, video_path: Path, expected_channel: str = "", *, publish_at: str = "") -> str | None:
        """Upload video to YouTube using OAuth2 credentials saved in YOUTUBE_TOKEN_FILE."""
        token_path = self._settings.youtube_token_file
        if not token_path.exists():
            logger.warning("YouTube upload skipped: OAuth token file not found at %s.", token_path)
            return None

        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
            from googleapiclient.http import MediaFileUpload

            creds = Credentials.from_authorized_user_file(
                str(token_path),
                scopes=None if expected_channel else ["https://www.googleapis.com/auth/youtube.upload"],
            )
            youtube = build("youtube", "v3", credentials=creds)
            if expected_channel:
                channels = youtube.channels().list(part="id",mine=True).execute().get("items",[])
                if [row.get("id") for row in channels] != [expected_channel]:
                    logger.error("YouTube token does not identify the selected channel")
                    return None

            desc = script.description
            if script.hashtags:
                desc = f"{desc}\n\n{' '.join(script.hashtags)}"

            body = {
                "snippet": {
                    "title": script.title[:100],
                    "description": desc[:5000],
                    "tags": script.tags[:15],
                    "categoryId": "22",  # People & Blogs / Education
                },
                "status": {
                    "privacyStatus": "public",
                    "selfDeclaredMadeForKids": False,
                },
            }
            if publish_at:
                from datetime import datetime, timezone
                when = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
                if when.tzinfo is None or when <= datetime.now(timezone.utc):
                    raise ValueError("Expected a future publish time with timezone")
                body["status"].update(privacyStatus="private", publishAt=publish_at)
            media = MediaFileUpload(str(video_path), mimetype="video/mp4", resumable=True)
            request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
            response = request.execute()
            yt_id = response.get("id")
            logger.info("Uploaded to YouTube successfully: video_id=%s", yt_id)
            if yt_id:
                # Thumbnail failure cannot undo a successful video upload.
                try:
                    from modules.video_checks import VideoLibrary,digest
                    cover = VideoLibrary(self._settings).cover(digest(video_path))
                    if cover.is_file():
                        youtube.thumbnails().set(videoId=yt_id,media_body=MediaFileUpload(
                            str(cover),mimetype="image/jpeg")).execute()
                except Exception as exc:
                    logger.warning("Thumbnail attachment failed for %s (%s)",yt_id,type(exc).__name__)
            return str(yt_id) if yt_id else None
        except Exception as exc:
            logger.exception("YouTube upload failed: %s", exc)
            return None

    def upload_facebook(
        self,
        script: GeneratedScript,
        video_path: Path,
        *,
        fb_approval_id: str = "",
        strict_approval: bool = False,
    ) -> str | None:
        """
        Upload Short Form videos via the official 3-step Facebook Page Reels API,
        and Long Form videos via the standard Facebook Page Video endpoint.

        MANDATORY BACKEND RESTRICTION:
        Never uploads any video/Reel to Facebook without explicit owner approval
        matching this exact video version (SHA-256) and target Facebook Page ID.
        Without approval, queues the video in `fb_video_approvals` and blocks upload.
        """
        if not self._settings.fb_page_id or not self._settings.fb_page_access_token:
            logger.warning("Facebook upload skipped: FB_PAGE_ID or FB_PAGE_ACCESS_TOKEN not configured.")
            return None

        from modules.fb_approval_gateway import FacebookApprovalRequiredError, FacebookManualApprovalGateway
        gateway = FacebookManualApprovalGateway(self._settings)
        page_id = self._settings.fb_page_id.strip()
        desc = script.description
        if script.hashtags:
            desc = f"{desc}\n\n{' '.join(script.hashtags)}"

        try:
            gateway.verify_explicit_approval(
                approval_id=fb_approval_id,
                video_path=video_path,
                target_page_id=page_id,
            )
        except FacebookApprovalRequiredError as exc:
            queued = gateway.queue_for_approval(
                video_path=video_path,
                title=script.title,
                description=desc,
                target_page_id=page_id,
            )
            logger.warning(
                "Facebook video upload BLOCKED pending explicit owner approval (approval_id=%s, page=%s): %s",
                queued.get("approval_id"),
                page_id,
                exc,
            )
            if strict_approval:
                raise FacebookApprovalRequiredError(str(exc), approval_record=queued) from exc
            return None

        if script.format == "short":
            try:
                caption = f"{script.title}\n\n{desc}"
                # Call official Meta 3-step Reels upload API (publish_all inserts the DB record)
                page_id = self._settings.fb_page_id.strip()
                token = self._settings.fb_page_access_token.strip()
                start_r = requests.post(
                    f"https://graph.facebook.com/v21.0/{page_id}/video_reels",
                    data={"upload_phase": "start", "access_token": token},
                    timeout=30,
                )
                start_r.raise_for_status()
                vid_id = str(start_r.json().get("video_id") or "")
                up_url = str(start_r.json().get("upload_url") or f"https://rupload.facebook.com/video-upload/v21.0/{vid_id}")
                if not vid_id:
                    raise RuntimeError(f"Reels start returned no video_id: {start_r.text}")
                with video_path.open("rb") as fh:
                    requests.post(
                        up_url,
                        headers={
                            "Authorization": f"OAuth {token}",
                            "offset": "0",
                            "file_size": str(video_path.stat().st_size),
                        },
                        data=fh.read(),
                        timeout=180,
                    ).raise_for_status()
                finish = requests.post(
                    f"https://graph.facebook.com/v21.0/{page_id}/video_reels",
                    data={
                        "upload_phase": "finish",
                        "video_id": vid_id,
                        "video_state": "PUBLISHED",
                        "description": caption[:2200],
                        "access_token": token,
                    },
                    timeout=30,
                )
                finish.raise_for_status()
                if not finish.json().get("success"):
                    return None
                gateway.mark_published(fb_approval_id, vid_id)
                logger.info("Uploaded approved Facebook Reel successfully: video_id=%s (approval=%s)", vid_id, fb_approval_id)
                return vid_id
            except Exception as exc:
                logger.warning("Facebook Reel delivery unconfirmed (%s). Check before resending.",type(exc).__name__)
                return None

        try:
            url = f"https://graph-video.facebook.com/v21.0/{self._settings.fb_page_id}/videos"
            with video_path.open("rb") as fh:
                resp = requests.post(
                    url,
                    data={
                        "access_token": self._settings.fb_page_access_token,
                        "title": script.title[:250],
                        "description": desc[:2000],
                    },
                    files={"source": (video_path.name, fh, "video/mp4")},
                    timeout=180,
                )
            resp.raise_for_status()
            fb_id = resp.json().get("id")
            if fb_id:
                gateway.mark_published(fb_approval_id, str(fb_id))
            logger.info("Uploaded approved video to Facebook Page successfully: video_id=%s (approval=%s)", fb_id, fb_approval_id)
            return str(fb_id) if fb_id else None
        except Exception as exc:
            logger.exception("Facebook upload failed: %s", exc)
            return None
