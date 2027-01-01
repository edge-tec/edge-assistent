"""Publishing & delivery integrations (Telegram Bot + generic Webhook for n8n/Zapier/Make)."""

from __future__ import annotations

import logging
from pathlib import Path

import requests

from src.models import PipelineResult

logger = logging.getLogger(__name__)

TELEGRAM_MAX_VIDEO_BYTES = 49 * 1024 * 1024  # Telegram Bot API standard 50MB upload limit


def send_to_telegram(
    bot_token: str,
    chat_id: str,
    result: PipelineResult,
    timeout: int = 120,
) -> tuple[bool, str]:
    """
    Send the rendered MP4 video and SEO caption to a Telegram chat or channel.
    Falls back to a text summary if the MP4 exceeds Telegram's 50MB Bot API limit.
    """
    from config.settings import live_settings
    if live_settings().dry_run:
        return False, "Dry run: Telegram delivery skipped."
    token = bot_token.strip()
    cid = chat_id.strip()
    if not token or not cid:
        return False, "Missing Telegram Bot Token or Chat ID."

    hashtags = " ".join(result.script.seo.hashtags[:6])
    caption_lines = [
        f"🎬 {result.script.title}",
        "",
        result.script.description[:400],
    ]
    if hashtags:
        caption_lines.extend(["", hashtags])
    caption = "\n".join(caption_lines)[:1020]

    video_path = result.video_path
    if not video_path.exists():
        return False, f"Video file not found: {video_path}"

    file_size = video_path.stat().st_size
    base_url = f"https://api.telegram.org/bot{token}"

    try:
        if file_size <= TELEGRAM_MAX_VIDEO_BYTES:
            with video_path.open("rb") as vf:
                resp = requests.post(
                    f"{base_url}/sendVideo",
                    data={
                        "chat_id": cid,
                        "caption": caption,
                        "supports_streaming": "true",
                    },
                    files={"video": (video_path.name, vf, "video/mp4")},
                    timeout=timeout,
                )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("ok"):
                logger.info("Sent video '%s' to Telegram chat %s.", video_path.name, cid)
                return True, f"Sent '{video_path.name}' to Telegram."
            return False, f"Telegram API error: {payload}"

        # File > 50MB: send notification text with local path and SEO summary
        msg = (
            f"{caption}\n\n"
            f"⚠️ Video size ({file_size / (1024 * 1024):.1f} MB) exceeds Telegram's 50MB bot limit.\n"
            f"Saved on server at: {video_path}"
        )
        resp = requests.post(
            f"{base_url}/sendMessage",
            json={"chat_id": cid, "text": msg},
            timeout=30,
        )
        resp.raise_for_status()
        return True, "Video > 50MB; sent completion notification + SEO caption to Telegram."
    except Exception as exc:
        logger.warning("Telegram delivery failed: %s", exc)
        return False, f"Telegram delivery failed: {exc}"


def notify_webhook(webhook_url: str, result: PipelineResult, timeout: int = 20) -> tuple[bool, str]:
    """POST completed video metadata & SEO pack to an automation webhook (Zapier/n8n/Make)."""
    from config.settings import live_settings
    if live_settings().dry_run:
        return False, "Dry run: webhook delivery skipped."
    url = webhook_url.strip()
    if not url:
        return False, "No webhook URL configured."

    payload = {
        "run_id": result.run_id,
        "title": result.script.title,
        "description": result.script.description,
        "video_format": result.script.video_format.value,
        "total_duration": round(result.total_duration, 2),
        "video_path": str(result.video_path.resolve()),
        "subtitle_path": str(result.subtitle_path.resolve()) if result.subtitle_path else None,
        "script_json_path": str(result.script_json_path.resolve()),
        "seo": result.script.seo.model_dump(),
        "warnings": result.warnings,
    }
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
        logger.info("Triggered webhook %s (status %d).", url, resp.status_code)
        return True, f"Webhook notified (HTTP {resp.status_code})."
    except Exception as exc:
        logger.warning("Webhook notification failed: %s", exc)
        return False, f"Webhook notification failed: {exc}"


def list_history_runs(output_dir: Path) -> list[dict]:
    """Scan output_dir and return metadata for all completed past video runs (newest first)."""
    if not output_dir.exists():
        return []

    runs: list[dict] = []
    for entry in sorted(output_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not entry.is_dir() or entry.name.startswith("_"):
            continue
        mp4s = [p for p in entry.glob("*.mp4") if not p.name.endswith("_raw.mp4")]
        if not mp4s:
            continue
        video_path = mp4s[0]
        script_json = entry / "script.json"
        srt_path = entry / "subtitles.srt"
        thumb_path = entry / "thumbnail.png"
        runs.append(
            {
                "run_id": entry.name,
                "run_dir": entry,
                "video_path": video_path,
                "script_json": script_json if script_json.exists() else None,
                "srt_path": srt_path if srt_path.exists() else None,
                "thumb_path": thumb_path if thumb_path.exists() else None,
                "size_mb": video_path.stat().st_size / (1024 * 1024),
            }
        )
    return runs
