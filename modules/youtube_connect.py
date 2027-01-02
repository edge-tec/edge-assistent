"""All-in-One YouTube Channel Connect Manager:
1. Auto-detect Channel ID from @handle or URL
2. Direct Client ID + Client Secret setup (no JSON upload needed)
3. Browser Web OAuth2 callback flow (works on localhost & remote VPS)
4. Live channel preview, scope check, connection test & disconnect
5. Zero-OAuth Read-Only Quick Connect (RSS + Data API)
6. Multi-channel account manager integrated with Video Calendar
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from modules import access
from config.settings import Settings
from modules.video_calendar import Calendar, account_path
from scripts.auth_youtube import YOUTUBE_ALL_SCOPES
from modules.youtube_probe import checked_token, save_secret

logger = logging.getLogger("modules.youtube_connect")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = PROJECT_ROOT / ".env"
DEFAULT_TOKEN_PATH = PROJECT_ROOT / "credentials" / "youtube_token.json"
DEFAULT_SECRETS_PATH = PROJECT_ROOT / "credentials" / "youtube_client_secrets.json"

# Short-lived CSRF state store for browser Web OAuth callbacks: state -> metadata
_STATE_TTL_SEC = 600.0


def _persist_env_updates(updates: dict[str, str]) -> None:
    existing: dict[str, str] = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                existing[k.strip()] = v.strip()
    for k, v in updates.items():
        clean = str(v).strip()
        existing[k] = clean
        os.environ[k] = clean
    ENV_PATH.write_text("\n".join(f"{k}={v}" for k, v in existing.items()) + "\n", encoding="utf-8")


# ==============================================================================
# Option 1 & 5: Auto-Resolve Channel ID from @handle / URL + Read-Only RSS Preview
# ==============================================================================
def extract_channel_hint(raw: str) -> tuple[str, str]:
    """Parse user input into ('id', 'UC...') or ('handle', '@name') or ('url', 'https://...')."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("Enter a YouTube @handle, channel URL, or UC... Channel ID.")

    if re.fullmatch(r"UC[A-Za-z0-9_-]{20,26}", text):
        return "id", text
    if text.startswith("@") and re.fullmatch(r"@[A-Za-z0-9._-]{2,60}", text):
        return "handle", text

    url_text = text if text.startswith(("http://", "https://")) else f"https://{text}"
    parsed = urlparse(url_text)
    host = (parsed.netloc or "").lower()
    if "youtube.com" in host or "youtu.be" in host:
        path = parsed.path.strip("/")
        m_ch = re.match(r"^channel/(UC[A-Za-z0-9_-]{20,26})", path)
        if m_ch:
            return "id", m_ch.group(1)
        m_h = re.match(r"^(@[A-Za-z0-9._-]{2,60})", path)
        if m_h:
            return "handle", m_h.group(1)
        return "url", url_text

    # Plain handle without '@'
    if re.fullmatch(r"[A-Za-z0-9._-]{2,60}", text):
        return "handle", "@" + text
    raise ValueError("Unrecognized YouTube channel reference. Paste @handle, channel URL, or UC... ID.")


def fetch_public_channel_rss(channel_id: str, limit: int = 5) -> list[dict[str, str]]:
    """Zero-OAuth public YouTube Atom RSS feed for recent videos of a UC... channel."""
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{20,26}", (channel_id or "").strip()):
        return []
    try:
        resp = requests.get(
            "https://www.youtube.com/feeds/videos.xml",
            params={"channel_id": channel_id.strip()},
            timeout=8,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        if not resp.ok:
            return []
        root = ET.fromstring(resp.text)
        ns = {
            "atom": "http://www.w3.org/2005/Atom",
            "yt": "http://www.youtube.com/xml/schemas/2015",
        }
        items: list[dict[str, str]] = []
        for entry in root.findall("atom:entry", ns)[: max(1, min(15, int(limit)))]:
            vid_el = entry.find("yt:videoId", ns)
            title_el = entry.find("atom:title", ns)
            pub_el = entry.find("atom:published", ns)
            vid = vid_el.text.strip() if (vid_el is not None and vid_el.text) else ""
            if not vid:
                continue
            items.append(
                {
                    "video_id": vid,
                    "title": title_el.text.strip() if (title_el is not None and title_el.text) else "",
                    "published": pub_el.text.strip()[:10] if (pub_el is not None and pub_el.text) else "",
                    "url": f"https://www.youtube.com/watch?v={vid}",
                }
            )
        return items
    except Exception as exc:
        logger.warning("YouTube RSS fetch skipped: %s", type(exc).__name__)
        return []


def resolve_youtube_channel(query: str, api_key: str = "") -> dict[str, Any]:
    """
    Resolve a YouTube @handle, URL, or UC... ID into structured channel metadata.
    Uses YouTube Data API v3 when api_key is set, or zero-key public page + RSS fallback.
    """
    kind, val = extract_channel_hint(query)
    key = (api_key or "").strip()

    # 1) Official YouTube Data API v3 when API key is available
    if key and kind in ("id", "handle"):
        params: dict[str, str] = {"part": "snippet,statistics", "key": key}
        if kind == "id":
            params["id"] = val
        else:
            params["forHandle"] = val
        try:
            resp = requests.get("https://www.googleapis.com/youtube/v3/channels", params=params, timeout=10)
            if resp.ok:
                items = resp.json().get("items") or []
                if items:
                    ch = items[0]
                    snip = ch.get("snippet", {})
                    stats = ch.get("statistics", {})
                    thumbs = snip.get("thumbnails", {})
                    avatar = (thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
                    cid = ch.get("id", "")
                    return {
                        "channel_id": cid,
                        "title": snip.get("title", ""),
                        "handle": snip.get("customUrl", val if kind == "handle" else ""),
                        "avatar_url": avatar,
                        "subscribers": int(stats.get("subscriberCount", 0) or 0),
                        "video_count": int(stats.get("videoCount", 0) or 0),
                        "view_count": int(stats.get("viewCount", 0) or 0),
                        "source": "youtube_data_api",
                        "recent_videos": fetch_public_channel_rss(cid, limit=5),
                    }
        except Exception as exc:
            logger.warning("YouTube Data API resolve failed (%s), using public fallback.", type(exc).__name__)

    # 2) Zero-API-Key public HTML / RSS resolution
    target_url = (
        f"https://www.youtube.com/channel/{val}"
        if kind == "id"
        else (f"https://www.youtube.com/{val}" if kind == "handle" else val)
    )
    cid = val if kind == "id" else ""
    title = ""
    avatar = ""
    handle = val if kind == "handle" else ""
    try:
        resp = requests.get(
            target_url,
            timeout=10,
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36", "Accept-Language": "en-US,en;q=0.9"},
        )
        if resp.ok:
            html = resp.text
            if not cid:
                for pat in (
                    r'"externalId"\s*:\s*"(UC[A-Za-z0-9_-]{20,26})"',
                    r'"browseId"\s*:\s*"(UC[A-Za-z0-9_-]{20,26})"',
                    r'channel_id=(UC[A-Za-z0-9_-]{20,26})',
                ):
                    m = re.search(pat, html)
                    if m:
                        cid = m.group(1)
                        break
            m_title = re.search(r'<meta\s+property="og:title"\s+content="([^"]+)"', html)
            if m_title:
                title = m_title.group(1).strip()
            m_img = re.search(r'<meta\s+property="og:image"\s+content="([^"]+)"', html)
            if m_img:
                avatar = m_img.group(1).strip()
            if not handle:
                m_h = re.search(r'"canonicalBaseUrl"\s*:\s*"/(@[A-Za-z0-9._-]+)"', html)
                if m_h:
                    handle = m_h.group(1)
    except Exception as exc:
        logger.warning("Public YouTube page fetch failed: %s", type(exc).__name__)

    if not cid:
        raise ValueError("Could not detect YouTube Channel ID (UC...) from that handle/URL.")

    return {
        "channel_id": cid,
        "title": title or handle or cid,
        "handle": handle,
        "avatar_url": avatar,
        "subscribers": None,
        "video_count": None,
        "view_count": None,
        "source": "public_rss",
        "recent_videos": fetch_public_channel_rss(cid, limit=5),
    }


# ==============================================================================
# Option 2: Direct Client ID & Client Secret Setup (No JSON File Upload Needed)
# ==============================================================================
def save_oauth_client_credentials(
    client_id: str,
    client_secret: str,
    redirect_uri: str = "http://localhost:8008/auth/youtube/callback",
    dest_path: Path | None = None,
) -> Path:
    """Write a valid Google OAuth client secrets JSON file from pasted Client ID & Client Secret."""
    cid = (client_id or "").strip()
    csec = (client_secret or "").strip()
    if not cid or not csec:
        raise ValueError("Both Google OAuth Client ID and Client Secret are required.")

    target = Path(dest_path) if dest_path else DEFAULT_SECRETS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    uris = list(
        dict.fromkeys(
            [
                redirect_uri.strip(),
                "http://localhost:8008/auth/youtube/callback",
                "http://127.0.0.1:8008/auth/youtube/callback",
                "http://localhost",
            ]
        )
    )
    payload = {
        "web": {
            "client_id": cid,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
            "client_secret": csec,
            "redirect_uris": uris,
        }
    }
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


def read_oauth_client_summary(secrets_path: Path | None = None) -> dict[str, Any]:
    """Return non-sensitive metadata about whether OAuth Client Secrets are configured."""
    target = Path(secrets_path) if secrets_path else DEFAULT_SECRETS_PATH
    if not target.is_file():
        return {"configured": False, "path": str(target), "client_type": "", "client_id_preview": ""}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        kind = "web" if "web" in data else ("installed" if "installed" in data else "")
        section = data.get(kind, {}) if kind else {}
        cid = str(section.get("client_id", ""))
        preview = (cid[:14] + "..." + cid[-18:]) if len(cid) > 36 else cid
        return {
            "configured": bool(cid and section.get("client_secret")),
            "path": str(target),
            "client_type": kind,
            "client_id_preview": preview,
        }
    except Exception:
        return {"configured": False, "path": str(target), "client_type": "invalid", "client_id_preview": ""}


# ==============================================================================
# Option 3: Browser Web OAuth2 Flow (Works on Localhost & Remote HTTPS VPS)
# ==============================================================================
def _oauth_state(state: str, metadata: dict | None = None) -> dict | None:
    """Share a one-time login between the dashboard and API processes."""
    key = access.fingerprint(state)
    with access.store() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS youtube_states(digest BLOB PRIMARY KEY, expires REAL, metadata TEXT)")
        db.execute("DELETE FROM youtube_states WHERE expires <= ?", (time.time(),))
        if metadata is not None:
            db.execute("INSERT INTO youtube_states VALUES(?,?,?)", (key, time.time()+_STATE_TTL_SEC, json.dumps(metadata)))
            return None
        row = db.execute("SELECT metadata FROM youtube_states WHERE digest=?", (key,)).fetchone()
        db.execute("DELETE FROM youtube_states WHERE digest=?", (key,))
        return json.loads(row[0]) if row else None


def default_web_redirect_uri(settings: Settings) -> str:
    base = (settings.public_base_url or "").strip().rstrip("/")
    if base.startswith(("http://", "https://")):
        return f"{base}/auth/youtube/callback"
    api_port = os.getenv("API_PORT", "8008").strip() or "8008"
    return f"http://localhost:{api_port}/auth/youtube/callback"


def build_web_oauth_url(
    settings: Settings,
    redirect_uri: str = "",
    label: str = "",
    make_default: bool = True,
) -> dict[str, str]:
    """Generate a Google OAuth2 authorization URL backed by a single-use CSRF state token."""
    from google_auth_oauthlib.flow import Flow

    secrets_path = Path(settings.youtube_client_secrets_file)
    if not secrets_path.is_file():
        raise FileNotFoundError(
            "Google OAuth Client ID/Secret সেট করা নেই। আগে Client ID ও Client Secret সেভ করুন অথবা JSON আপলোড করুন।"
        )

    callback = (redirect_uri or default_web_redirect_uri(settings)).strip()
    flow = Flow.from_client_secrets_file(str(secrets_path), scopes=YOUTUBE_ALL_SCOPES, redirect_uri=callback, autogenerate_code_verifier=True)
    state = secrets.token_urlsafe(24)
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
        state=state,
    )
    _oauth_state(state, {
        "redirect_uri": callback,
        "secrets_path": str(secrets_path),
        "label": (label or "").strip(),
        "make_default": bool(make_default),
        "code_verifier": flow.code_verifier,
    })
    return {"auth_url": auth_url, "redirect_uri": callback, "state": state}


def _fetch_authenticated_channel_info(creds: Any) -> dict[str, Any]:
    from googleapiclient.discovery import build

    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    res = yt.channels().list(part="snippet,statistics", mine=True).execute()
    items = res.get("items") or []
    if not items:
        return {"channel_id": "", "title": "YouTube Account (No Channel Yet)", "handle": "", "avatar_url": "", "subscribers": 0, "video_count": 0, "view_count": 0}
    if len(items)!=1:
        raise ValueError("Select a single YouTube channel")
    ch = items[0]
    snip = ch.get("snippet", {})
    stats = ch.get("statistics", {})
    thumbs = snip.get("thumbnails", {})
    avatar = (thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
    return {
        "channel_id": ch.get("id", ""),
        "title": snip.get("title", ""),
        "handle": snip.get("customUrl", ""),
        "avatar_url": avatar,
        "subscribers": int(stats.get("subscriberCount", 0) or 0),
        "video_count": int(stats.get("videoCount", 0) or 0),
        "view_count": int(stats.get("viewCount", 0) or 0),
    }


def complete_web_oauth(state: str, code: str, settings: Settings) -> dict[str, Any]:
    """Complete Web OAuth callback: exchange code -> fetch channel -> persist default or multi-channel token."""
    from google_auth_oauthlib.flow import Flow

    meta = _oauth_state((state or "").strip()) if (code or "").strip() else None
    if not meta:
        raise ValueError("OAuth session expired or invalid state. Please start YouTube Connect again.")
    if not (code or "").strip():
        raise ValueError("Missing authorization code from Google.")

    flow = Flow.from_client_secrets_file(
        meta["secrets_path"],
        scopes=YOUTUBE_ALL_SCOPES,
        redirect_uri=meta["redirect_uri"],
        code_verifier=meta["code_verifier"],
    )
    flow.fetch_token(code=code.strip())
    creds = flow.credentials
    token_json = creds.to_json()

    info = checked_token(creds,settings.youtube_channel_id if meta["make_default"] else "")
    channel_id = info.get("channel_id", "")
    if not channel_id:
        raise ValueError("Authenticated Google account has no YouTube channel.")
    label = meta["label"] or info.get("title") or channel_id

    saved_path: Path | None = None
    account_key = "default"
    if meta["make_default"] or not settings.youtube_token_file.is_file():
        saved_path = Path(settings.youtube_token_file).resolve()
        save_secret(saved_path,token_json)
        updates = {"YOUTUBE_TOKEN_FILE": str(saved_path)}
        if channel_id:
            updates["YOUTUBE_CHANNEL_ID"] = channel_id
        _persist_env_updates(updates)
    else:
        account_key = Calendar(settings).add_account("youtube", label, channel_id, token_json)
        saved_path = account_path(account_key)

    return {
        "status": "connected",
        "account_key": account_key,
        "label": label,
        "token_path": str(saved_path),
        "channel": info,
    }


# ==============================================================================
# Option 4: Live Channel Preview, Scope Check, Test Connection & Disconnect
# ==============================================================================
def _summarize_scopes(scopes: list[str] | tuple[str, ...] | None) -> dict[str, bool]:
    joined = set(scopes.split() if isinstance(scopes,str) else scopes or ())
    joined = {x.removeprefix("https://www.googleapis.com/auth/") for x in joined}
    return {
        "upload": bool(joined & {"youtube","youtube.upload","youtube.force-ssl"}),
        "analytics": "yt-analytics.readonly" in joined,
        "comments": "youtube.force-ssl" in joined,
    }


def inspect_youtube_connection(settings: Settings, live_check: bool = True) -> dict[str, Any]:
    """Inspect default YouTube OAuth token, scopes, live channel profile, and read-only channel status."""
    token_path = Path(settings.youtube_token_file)
    secrets_info = read_oauth_client_summary(Path(settings.youtube_client_secrets_file))
    result: dict[str, Any] = {
        "oauth_connected": False,
        "read_only_connected": False,
        "oauth_configured": token_path.is_file(),
        "channel_id": settings.youtube_channel_id.strip(),
        "token_file": str(token_path),
        "oauth_client": secrets_info,
        "scopes": {"upload": False, "analytics": False, "comments": False},
        "channel": None,
        "error": "",
    }

    if token_path.is_file():
        try:
            raw = json.loads(token_path.read_text(encoding="utf-8"))
            result["scopes"] = _summarize_scopes(raw.get("scopes"))
            result["oauth_configured"] = bool(raw.get("refresh_token") or raw.get("token"))
            if live_check and result["oauth_configured"]:
                from google.auth.transport.requests import Request
                from google.oauth2.credentials import Credentials

                creds = Credentials.from_authorized_user_file(str(token_path))
                if creds.expired and creds.refresh_token:
                    creds.refresh(Request())
                    save_secret(token_path,creds.to_json())
                info = _fetch_authenticated_channel_info(creds)
                if not info.get("channel_id") or (result["channel_id"] and result["channel_id"] != info["channel_id"]):
                    raise ValueError("Unexpected YouTube channel")
                result["oauth_connected"] = True
                result["channel"] = info
                if info.get("channel_id") and not result["channel_id"]:
                    result["channel_id"] = info["channel_id"]
                    _persist_env_updates({"YOUTUBE_CHANNEL_ID": info["channel_id"]})
        except Exception as exc:
            result["error"] = "OAuth যাচাই করা যায়নি। চ্যানেল ও অনুমতি পরীক্ষা করুন।"

    if result["channel"] is None and result["channel_id"] and live_check:
        try:
            info = resolve_youtube_channel(result["channel_id"], api_key=settings.youtube_api_key)
            result["channel"] = info
            result["read_only_connected"] = bool(info.get("channel_id") == result["channel_id"] and
                (info.get("source") == "youtube_data_api" or info.get("recent_videos")))
        except Exception as exc:
            if not result["error"]:
                result["error"] = str(exc)

    return result


def disconnect_default_youtube(settings: Settings) -> dict[str, Any]:
    """Safely remove the default YouTube OAuth token file while preserving multi-channel accounts."""
    token_path = Path(settings.youtube_token_file)
    removed = False
    if token_path.is_file():
        token_path.unlink(missing_ok=True)
        removed = True
    return {"status": "disconnected", "removed_token_file": removed}


# ==============================================================================
# Option 6: Multi-Channel Manager Helpers
# ==============================================================================
def list_youtube_channels(settings: Settings) -> list[dict[str, Any]]:
    """List all configured YouTube channels (Default + Video Calendar multi-accounts)."""
    cal = Calendar(settings)
    rows = [a for a in cal.accounts() if a.get("platform") == "youtube"]
    for r in rows:
        r["is_default"] = (r.get("key") == "default") or (
            bool(settings.youtube_channel_id) and r.get("target") == settings.youtube_channel_id
        )
    return rows


def set_default_youtube_channel(settings: Settings, account_key: str) -> dict[str, Any]:
    """Promote an existing multi-channel YouTube account to be the active default channel."""
    cal = Calendar(settings)
    match = next((a for a in cal.accounts() if a["platform"] == "youtube" and a["key"] == account_key), None)
    if not match:
        raise ValueError("YouTube account not found.")
    if account_key == "default":
        return {"status": "already_default", "channel_id": match["target"]}
    src = account_path(account_key)
    if not src.is_file():
        raise ValueError("Token file missing for that channel.")
    DEFAULT_TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_TOKEN_PATH.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    try:
        DEFAULT_TOKEN_PATH.chmod(0o600)
    except OSError:
        pass
    _persist_env_updates(
        {
            "YOUTUBE_CHANNEL_ID": match["target"],
            "YOUTUBE_TOKEN_FILE": str(DEFAULT_TOKEN_PATH),
        }
    )
    return {"status": "default_updated", "channel_id": match["target"], "label": match["label"]}
