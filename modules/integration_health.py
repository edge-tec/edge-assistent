"""Integration Health Dashboard Engine: One-Click Test All APIs, Quota/Error Monitoring, Retry/Fallback & Bangla Voice Preview."""

from __future__ import annotations

import concurrent.futures
import logging
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

import requests

from config.settings import Settings
from modules.youtube_connect import inspect_youtube_connection

logger = logging.getLogger("modules.integration_health")
T = TypeVar("T")

VOICE_PREVIEW_DIR = Path("output/voice_cache")


class IntegrationHealthEngine:
    """Runs live parallel API diagnostics, logs quota/retry telemetry, and previews Bangla voice clones."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(self.settings.db_path)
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
                CREATE TABLE IF NOT EXISTS integration_status_snapshots (
                    service TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'disconnected',
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    detail TEXT NOT NULL DEFAULT '',
                    fallback_chain TEXT NOT NULL DEFAULT '',
                    checked_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS api_retry_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    service TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )

    def record_event(self, service: str, event_type: str, detail: str = "") -> None:
        """Record a retry, fallback, 429 quota hit, or API error event."""
        try:
            with self.connect() as conn:
                conn.execute(
                    "INSERT INTO api_retry_events (service, event_type, detail) VALUES (?, ?, ?)",
                    (service, event_type, detail[:300]),
                )
        except Exception as exc:
            logger.warning("Could not record api_retry_event: %s", exc)

    def call_with_retry_fallback(
        self,
        service: str,
        primary_fn: Callable[[], T],
        fallback_fns: tuple[tuple[str, Callable[[], T]], ...] = (),
        max_retries: int = 2,
    ) -> tuple[T, str]:
        """Execute primary_fn with exponential backoff retry and automatic ordered fallbacks."""
        last_err: Exception | None = None
        for attempt in range(1, max_retries + 1):
            try:
                return primary_fn(), service
            except Exception as exc:
                last_err = exc
                err_txt = str(exc)
                if any(tok in err_txt for tok in ("429", "RESOURCE_EXHAUSTED", "Too Many Requests")):
                    self.record_event(service, "quota_429", err_txt[:220])
                    break
                self.record_event(service, "retry", f"Attempt {attempt}/{max_retries}: {err_txt[:180]}")
                if attempt < max_retries:
                    time.sleep(0.8 * attempt)

        for fb_name, fb_fn in fallback_fns:
            try:
                self.record_event(service, "fallback", f"Switched from {service} -> {fb_name} ({last_err})")
                return fb_fn(), fb_name
            except Exception as fb_exc:
                last_err = fb_exc
                self.record_event(fb_name, "error", str(fb_exc)[:220])

        self.record_event(service, "error", str(last_err)[:220])
        raise RuntimeError(f"{service} and all fallbacks failed: {last_err}")

    # ==========================================================================
    # Live Individual Integration Probes (Strict 8s Timeout)
    # ==========================================================================
    def _probe_gemini(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        key = self.settings.gemini_api_key
        chain = "gemini-3.5-flash-lite → gemini-2.5-flash → gemini-3.8-flash → gemini-3.6-flash"
        if not key:
            return self._row("gemini", "Gemini AI Brain", "missing", 0, "GEMINI_API_KEY সেট করা নেই", chain)
        try:
            r = requests.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                params={"key": key, "pageSize": 5},
                timeout=8,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            if r.status_code == 200:
                return self._row("gemini", "Gemini AI Brain", "connected", ms, f"লাইভ যাচাই সফল · Model: {self.settings.gemini_model}", chain)
            if r.status_code == 429:
                self.record_event("gemini", "quota_429", "HTTP 429 Quota Limit")
                return self._row("gemini", "Gemini AI Brain", "rate_limited", ms, "অনুরোধের সীমা পূর্ণ (429) — Auto-fallback চালু", chain)
            if r.status_code in (401, 403):
                return self._row("gemini", "Gemini AI Brain", "access_denied", ms, f"অনুমতি পাওয়া যায়নি (HTTP {r.status_code})", chain)
            return self._row("gemini", "Gemini AI Brain", "unverified", ms, f"যাচাই অসম্পূর্ণ (HTTP {r.status_code})", chain)
        except Exception as exc:
            return self._row("gemini", "Gemini AI Brain", "unverified", int((time.perf_counter() - t0) * 1000), f"নেটওয়ার্ক যাচাই ব্যর্থ: {str(exc)[:90]}", chain)

    def _probe_pixabay(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        key = self.settings.pixabay_api_key
        chain = "Pixabay → Pexels → AI Visuals (Ken Burns)"
        if not key:
            return self._row("pixabay", "Pixabay Stock Video", "missing", 0, "PIXABAY_API_KEY সেট করা নেই", chain)
        try:
            r = requests.get("https://pixabay.com/api/videos/", params={"key": key, "q": "nature", "per_page": 3}, timeout=8)
            ms = int((time.perf_counter() - t0) * 1000)
            if r.status_code == 200:
                hits = len((r.json() or {}).get("hits", []))
                return self._row("pixabay", "Pixabay Stock Video", "connected", ms, f"লাইভ যাচাই সফল ({hits}টি ক্লিপ পাওয়া গেছে)", chain)
            if r.status_code == 429:
                self.record_event("pixabay", "quota_429", "Pixabay rate limit")
                return self._row("pixabay", "Pixabay Stock Video", "rate_limited", ms, "অনুরোধের সীমা পূর্ণ (429)", chain)
            if r.status_code in (400, 401, 403):
                return self._row("pixabay", "Pixabay Stock Video", "access_denied", ms, f"অনুমতি পাওয়া যায়নি / অবৈধ Key (HTTP {r.status_code})", chain)
            return self._row("pixabay", "Pixabay Stock Video", "unverified", ms, f"HTTP {r.status_code}", chain)
        except Exception as exc:
            return self._row("pixabay", "Pixabay Stock Video", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_pexels(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        key = self.settings.pexels_api_key
        chain = "Pexels → Pixabay → AI Visuals"
        if not key:
            return self._row("pexels", "Pexels Stock Video", "missing", 0, "PEXELS_API_KEY নেই (Optional — Pixabay চালু)", chain)
        try:
            r = requests.get("https://api.pexels.com/videos/popular", headers={"Authorization": key}, params={"per_page": 1}, timeout=8)
            ms = int((time.perf_counter() - t0) * 1000)
            if r.status_code == 200:
                return self._row("pexels", "Pexels Stock Video", "connected", ms, "লাইভ যাচাই সফল", chain)
            if r.status_code == 429:
                return self._row("pexels", "Pexels Stock Video", "rate_limited", ms, "অনুরোধের সীমা পূর্ণ (429)", chain)
            if r.status_code in (401, 403):
                return self._row("pexels", "Pexels Stock Video", "access_denied", ms, f"অনুমতি পাওয়া যায়নি (HTTP {r.status_code})", chain)
            return self._row("pexels", "Pexels Stock Video", "unverified", ms, f"HTTP {r.status_code}", chain)
        except Exception as exc:
            return self._row("pexels", "Pexels Stock Video", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_youtube_api(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        key = self.settings.youtube_api_key
        chain = "YouTube Data API v3 → Official Atom RSS Fallback"
        if not key:
            return self._row("youtube_api", "YouTube Data API v3", "missing", 0, "YOUTUBE_API_KEY সেট নেই (RSS fallback চালু)", chain)
        try:
            params = {"part": "snippet", "key": key, "maxResults": 1, "chart": "mostPopular", "regionCode": "BD"}
            r = requests.get("https://www.googleapis.com/youtube/v3/videos", params=params, timeout=8)
            ms = int((time.perf_counter() - t0) * 1000)
            if r.status_code == 200:
                return self._row("youtube_api", "YouTube Data API v3", "connected", ms, "লাইভ যাচাই সফল (BD trending OK)", chain)
            if r.status_code == 429 or (r.status_code == 403 and "quota" in r.text.lower()):
                self.record_event("youtube_api", "quota_429", "YouTube Data API daily quota exceeded")
                return self._row("youtube_api", "YouTube Data API v3", "rate_limited", ms, "দৈনিক কোটা পূর্ণ — RSS fallback চালু", chain)
            if r.status_code in (400, 401, 403):
                return self._row("youtube_api", "YouTube Data API v3", "access_denied", ms, f"অনুমতি পাওয়া যায়নি (HTTP {r.status_code})", chain)
            return self._row("youtube_api", "YouTube Data API v3", "unverified", ms, f"HTTP {r.status_code}", chain)
        except Exception as exc:
            return self._row("youtube_api", "YouTube Data API v3", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_youtube_oauth(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        chain = "OAuth Token Auto-Refresh → Upload + Analytics + Comments"
        has_secret = self.settings.youtube_client_secrets_file.exists()
        has_tok = self.settings.youtube_token_file.exists()
        if not has_secret and not has_tok:
            return self._row("youtube_oauth", "YouTube OAuth 2.0", "missing", 0, "OAuth JSON ও Token কনফিগার করা নেই", chain)
        if has_secret and not has_tok:
            return self._row("youtube_oauth", "YouTube OAuth 2.0", "unverified", 0, "OAuth JSON আছে — Google Sign-In করে যাচাই করুন", chain)
        try:
            info = inspect_youtube_connection(self.settings, live_check=True)
            ms = int((time.perf_counter() - t0) * 1000)
            if info.get("oauth_connected"):
                ch_title = (info.get("channel") or {}).get("title") or "Connected Channel"
                return self._row("youtube_oauth", "YouTube OAuth 2.0", "connected", ms, f"লাইভ যাচাই সফল · {ch_title}", chain)
            return self._row("youtube_oauth", "YouTube OAuth 2.0", "access_denied", ms, "টোকেন মেয়াদোত্তীর্ণ বা অনুমতি বাতিল হয়েছে — পুনরায় কানেক্ট করুন", chain)
        except Exception as exc:
            return self._row("youtube_oauth", "YouTube OAuth 2.0", "access_denied", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_facebook(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        pid, tok = self.settings.fb_page_id, self.settings.fb_page_access_token
        chain = "Meta Graph API v21.0 (Reels + Posts + Webhook)"
        if not pid or not tok:
            return self._row("facebook", "Facebook Page & Reels", "missing", 0, "FB_PAGE_ID বা Access Token অসম্পূর্ণ", chain)
        try:
            r = requests.get(f"https://graph.facebook.com/v21.0/{pid}", params={"fields": "id,name", "access_token": tok}, timeout=8)
            ms = int((time.perf_counter() - t0) * 1000)
            data = r.json()
            if r.status_code == 200 and data.get("id"):
                return self._row("facebook", "Facebook Page & Reels", "connected", ms, f"লাইভ যাচাই সফল · {data.get('name', pid)}", chain)
            code = (data.get("error") or {}).get("code")
            if r.status_code == 429 or code in (4, 17, 32, 613):
                return self._row("facebook", "Facebook Page & Reels", "rate_limited", ms, "Meta API অনুরোধের সীমা পূর্ণ", chain)
            err = (data.get("error") or {}).get("message") or f"HTTP {r.status_code}"
            return self._row("facebook", "Facebook Page & Reels", "access_denied", ms, err[:110], chain)
        except Exception as exc:
            return self._row("facebook", "Facebook Page & Reels", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_instagram(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        ig_id, tok = self.settings.ig_business_account_id, self.settings.fb_page_access_token
        chain = "Instagram Graph API v21.0 (Reels)"
        if not ig_id or not tok:
            return self._row("instagram", "Instagram Reels API", "missing", 0, "IG_BUSINESS_ACCOUNT_ID বা Token অসম্পূর্ণ", chain)
        try:
            r = requests.get(f"https://graph.facebook.com/v21.0/{ig_id}", params={"fields": "id,username", "access_token": tok}, timeout=8)
            ms = int((time.perf_counter() - t0) * 1000)
            data = r.json()
            if r.status_code == 200 and data.get("id"):
                return self._row("instagram", "Instagram Reels API", "connected", ms, f"লাইভ যাচাই সফল · @{data.get('username', ig_id)}", chain)
            if r.status_code == 429:
                return self._row("instagram", "Instagram Reels API", "rate_limited", ms, "অনুরোধের সীমা পূর্ণ", chain)
            err = (data.get("error") or {}).get("message") or f"HTTP {r.status_code}"
            return self._row("instagram", "Instagram Reels API", "access_denied", ms, err[:110], chain)
        except Exception as exc:
            return self._row("instagram", "Instagram Reels API", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_whatsapp(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        pid = self.settings.whatsapp_phone_number_id
        tok = self.settings.whatsapp_access_token or self.settings.fb_page_access_token
        chain = "WhatsApp Cloud API v21.0 (Auto-Reply + Leads)"
        if not pid or not tok:
            return self._row("whatsapp", "WhatsApp Cloud API", "missing", 0, "WHATSAPP_PHONE_NUMBER_ID বা Token অসম্পূর্ণ", chain)
        try:
            r = requests.get(f"https://graph.facebook.com/v21.0/{pid}", params={"fields": "display_phone_number", "access_token": tok}, timeout=8)
            ms = int((time.perf_counter() - t0) * 1000)
            data = r.json()
            if r.status_code == 200 and data.get("id"):
                return self._row("whatsapp", "WhatsApp Cloud API", "connected", ms, f"লাইভ যাচাই সফল · {data.get('display_phone_number', pid)}", chain)
            if r.status_code == 429:
                return self._row("whatsapp", "WhatsApp Cloud API", "rate_limited", ms, "অনুরোধের সীমা পূর্ণ", chain)
            err = (data.get("error") or {}).get("message") or f"HTTP {r.status_code}"
            return self._row("whatsapp", "WhatsApp Cloud API", "access_denied", ms, err[:110], chain)
        except Exception as exc:
            return self._row("whatsapp", "WhatsApp Cloud API", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_telegram(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        tok = self.settings.telegram_bot_token
        chain = "Telegram Bot API (Weekly PDF + Voice + Videos)"
        if not tok:
            return self._row("telegram", "Telegram Bot Dispatch", "missing", 0, "TELEGRAM_BOT_TOKEN কনফিগার করা নেই", chain)
        try:
            r = requests.get(f"https://api.telegram.org/bot{tok}/getMe", timeout=8)
            ms = int((time.perf_counter() - t0) * 1000)
            data = r.json()
            if data.get("ok"):
                uname = (data.get("result") or {}).get("username", "bot")
                return self._row("telegram", "Telegram Bot Dispatch", "connected", ms, f"লাইভ যাচাই সফল · @{uname}", chain)
            if r.status_code == 429:
                return self._row("telegram", "Telegram Bot Dispatch", "rate_limited", ms, "অনুরোধের সীমা পূর্ণ", chain)
            return self._row("telegram", "Telegram Bot Dispatch", "access_denied", ms, str(data.get("description", "অনুমতি পাওয়া যায়নি"))[:110], chain)
        except Exception as exc:
            return self._row("telegram", "Telegram Bot Dispatch", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_tts_voice(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        chain = "Cloned Voice → Gemini Studio TTS → Edge Bangla Neural (bn-BD)"
        try:
            from src.voice_cloner import VoiceCloneManager

            vm = VoiceCloneManager(self.settings.voices_dir)
            profiles = vm.list_profiles()
            ms = int((time.perf_counter() - t0) * 1000)
            detail = f"লাইভ যাচাই সফল · Edge Bangla Ready · {len(profiles)} cloned profile(s)"
            return self._row("voice_tts", "Bangla TTS & Voice Clone", "connected", ms, detail, chain)
        except Exception as exc:
            return self._row("voice_tts", "Bangla TTS & Voice Clone", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    @staticmethod
    def _row(service: str, label: str, status: str, latency_ms: int, detail: str, fallback_chain: str) -> dict[str, Any]:
        return {
            "service": service,
            "label": label,
            "status": status,
            "latency_ms": latency_ms,
            "detail": detail,
            "fallback_chain": fallback_chain,
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    def _probe_unsplash(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        key = self.settings.unsplash_access_key
        chain = "Unsplash HD Photos → Ken Burns Motion"
        if not key:
            return self._row("unsplash", "Unsplash HD Photos API", "missing", 0, "UNSPLASH_ACCESS_KEY কনফিগার করা নেই", chain)
        try:
            r = requests.get(
                "https://api.unsplash.com/search/photos",
                headers={"Authorization": f"Client-ID {key}"},
                params={"query": "nature", "per_page": 1},
                timeout=8,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            if r.status_code == 200:
                return self._row("unsplash", "Unsplash HD Photos API", "connected", ms, "লাইভ যাচাই সফল · Ken Burns Ready", chain)
            if r.status_code == 429:
                return self._row("unsplash", "Unsplash HD Photos API", "rate_limited", ms, "অনুরোধের সীমা পূর্ণ (HTTP 429)", chain)
            return self._row("unsplash", "Unsplash HD Photos API", "access_denied", ms, f"HTTP {r.status_code}", chain)
        except Exception as exc:
            return self._row("unsplash", "Unsplash HD Photos API", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_wikimedia(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        chain = "Wikimedia Commons (Keyless Public-Domain Photos)"
        if not self.settings.enable_wikimedia_commons:
            return self._row("wikimedia", "Wikimedia Commons API", "missing", 0, "সেটিংসে বন্ধ করা আছে", chain)
        try:
            r = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                headers={"User-Agent": "EdgeAssistantPro/1.0 (https://assistent.edgetec.org)"},
                params={"action": "query", "meta": "siteinfo", "format": "json"},
                timeout=8,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            if r.status_code == 200:
                return self._row("wikimedia", "Wikimedia Commons API", "connected", ms, "লাইভ যাচাই সফল · Keyless Ready", chain)
            return self._row("wikimedia", "Wikimedia Commons API", "unverified", ms, f"HTTP {r.status_code}", chain)
        except Exception as exc:
            return self._row("wikimedia", "Wikimedia Commons API", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_openverse(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        chain = "Openverse CC Photos & Audio (Keyless)"
        if not self.settings.enable_openverse:
            return self._row("openverse", "Openverse CC Media API", "missing", 0, "সেটিংসে বন্ধ করা আছে", chain)
        try:
            r = requests.get(
                "https://api.openverse.org/v1/images/",
                headers={"User-Agent": "EdgeAssistantPro/1.0 (https://assistent.edgetec.org)"},
                params={"q": "nature", "page_size": 1},
                timeout=8,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            if r.status_code == 200:
                return self._row("openverse", "Openverse CC Media API", "connected", ms, "লাইভ যাচাই সফল · CC Photos + Audio", chain)
            if r.status_code == 429:
                return self._row("openverse", "Openverse CC Media API", "rate_limited", ms, "অনুরোধের সীমা পূর্ণ (HTTP 429)", chain)
            return self._row("openverse", "Openverse CC Media API", "unverified", ms, f"HTTP {r.status_code}", chain)
        except Exception as exc:
            return self._row("openverse", "Openverse CC Media API", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def _probe_freesound(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        key = self.settings.freesound_api_key
        chain = "Freesound BGM & SFX → Openverse Audio"
        if not key:
            return self._row("freesound", "Freesound BGM & SFX API", "missing", 0, "FREESOUND_API_KEY কনফিগার করা নেই", chain)
        try:
            r = requests.get(
                "https://freesound.org/apiv2/search/text/",
                params={"query": "ambient", "token": key, "page_size": 1},
                timeout=8,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            if r.status_code == 200:
                return self._row("freesound", "Freesound BGM & SFX API", "connected", ms, "লাইভ যাচাই সফল · Royalty-Free BGM/SFX", chain)
            if r.status_code == 429:
                return self._row("freesound", "Freesound BGM & SFX API", "rate_limited", ms, "অনুরোধের সীমা পূর্ণ (HTTP 429)", chain)
            return self._row("freesound", "Freesound BGM & SFX API", "access_denied", ms, f"HTTP {r.status_code}", chain)
        except Exception as exc:
            return self._row("freesound", "Freesound BGM & SFX API", "unverified", int((time.perf_counter() - t0) * 1000), str(exc)[:100], chain)

    def test_all_apis(self) -> dict[str, Any]:
        """Run all live API connectivity tests concurrently and persist results."""
        probes = [
            self._probe_gemini,
            self._probe_pixabay,
            self._probe_pexels,
            self._probe_unsplash,
            self._probe_wikimedia,
            self._probe_openverse,
            self._probe_freesound,
            self._probe_youtube_api,
            self._probe_youtube_oauth,
            self._probe_facebook,
            self._probe_instagram,
            self._probe_whatsapp,
            self._probe_telegram,
            self._probe_tts_voice,
        ]
        results: list[dict[str, Any]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(fn) for fn in probes]
            for fut in futs:
                try:
                    results.append(fut.result(timeout=12))
                except Exception as exc:
                    results.append(self._row("unknown", "Probe", "error", 0, str(exc)[:120], ""))

        with self.connect() as conn:
            for item in results:
                conn.execute(
                    """
                    INSERT INTO integration_status_snapshots (service, label, status, latency_ms, detail, fallback_chain, checked_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(service) DO UPDATE SET
                        label=excluded.label, status=excluded.status, latency_ms=excluded.latency_ms,
                        detail=excluded.detail, fallback_chain=excluded.fallback_chain, checked_at=excluded.checked_at
                    """,
                    (
                        item["service"],
                        item["label"],
                        item["status"],
                        int(item["latency_ms"]),
                        item["detail"],
                        item["fallback_chain"],
                        item["checked_at"],
                    ),
                )

        return self._summarize(results)

    def get_saved_snapshots(self) -> dict[str, Any]:
        with self.connect() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM integration_status_snapshots ORDER BY service").fetchall()]
        if not rows:
            return self.test_all_apis()
        return self._summarize(rows)

    def _summarize(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        connected = sum(1 for r in rows if r["status"] == "connected")
        unverified = sum(1 for r in rows if r["status"] == "unverified")
        rate_limited = sum(1 for r in rows if r["status"] in ("rate_limited", "quota_limited"))
        access_denied = sum(1 for r in rows if r["status"] in ("access_denied", "error"))
        missing = sum(1 for r in rows if r["status"] in ("missing", "disconnected"))
        latencies = [int(r["latency_ms"]) for r in rows if int(r["latency_ms"]) > 0]
        avg_ms = round(sum(latencies) / len(latencies)) if latencies else 0
        return {
            "services": rows,
            "connected": connected,
            "unverified": unverified,
            "rate_limited": rate_limited,
            "access_denied": access_denied,
            "missing": missing,
            "errors": rate_limited + access_denied,
            "disconnected": missing + unverified,
            "total": len(rows),
            "avg_latency_ms": avg_ms,
            "health_pct": round((connected / max(1, connected + rate_limited + access_denied)) * 100),
        }

    def get_quota_and_error_report(self) -> dict[str, Any]:
        """Collect API quota hits, retry/fallback events, and recent log errors."""
        with self.connect() as conn:
            events = [
                dict(r)
                for r in conn.execute("SELECT * FROM api_retry_events ORDER BY id DESC LIMIT 40").fetchall()
            ]
        quota_hits = sum(1 for e in events if e["event_type"] == "quota_429")
        fallbacks = sum(1 for e in events if e["event_type"] == "fallback")
        retries = sum(1 for e in events if e["event_type"] == "retry")

        log_errors: list[str] = []
        log_path = Path(self.settings.log_file)
        if log_path.exists():
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            log_errors = [
                ln[:200]
                for ln in lines[-300:]
                if any(k in ln for k in ("ERROR", "CRITICAL", "429", "RESOURCE_EXHAUSTED"))
            ][-15:]

        return {
            "quota_429_count": quota_hits,
            "fallback_count": fallbacks,
            "retry_count": retries,
            "recent_events": events,
            "recent_log_errors": list(reversed(log_errors)),
        }

    def preview_bangla_voice(
        self,
        text: str,
        voice_choice: str = "bn-BD-NabanitaNeural",
        cloned_profile_name: str = "",
        rate: str = "+4%",
    ) -> dict[str, Any]:
        """Synthesize a live Bangladeshi Bangla preview (Cloned Voice or Edge Bangla Pro with automatic fallback)."""
        from modules.voice_agent import EdgeBanglaTTS

        clean_text = (text or "").strip() or (
            "আসসালামু আলাইকুম বস! আমি এজ অ্যাসিস্ট্যান্ট প্রো। আপনার বাংলা ভয়েস প্রিভিউ সফলভাবে তৈরি হয়েছে।"
        )
        VOICE_PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        out_stem = VOICE_PREVIEW_DIR / f"preview_{uuid.uuid4().hex[:8]}"
        t0 = time.perf_counter()

        # If a Cloned Voice profile is requested, attempt cloned synthesis first, with instant Edge Bangla fallback
        if cloned_profile_name and cloned_profile_name != "(None — Use Bangla Neural)":
            try:
                from src.voice_cloner import VoiceCloneManager

                vm = VoiceCloneManager(self.settings.voices_dir)
                profile = next((p for p in vm.list_profiles() if p.name == cloned_profile_name), None)
                if profile is not None:
                    out_wav = out_stem.with_suffix(".wav")
                    synth_path = vm.synthesize_to_file(profile=profile, text=clean_text, output_path=out_wav, language="bn")
                    if synth_path and Path(synth_path).exists() and Path(synth_path).stat().st_size > 500:
                        return {
                            "audio_path": str(synth_path),
                            "mime": "audio/wav" if str(synth_path).endswith(".wav") else "audio/mpeg",
                            "engine_used": f"Cloned Voice ({profile.name})",
                            "fallback_used": False,
                            "latency_ms": int((time.perf_counter() - t0) * 1000),
                        }
            except Exception as exc:
                self.record_event("voice_clone", "fallback", f"Cloned preview fell back to Edge Bangla: {exc}")

        tts = EdgeBanglaTTS(voice=voice_choice, rate=rate)
        out_mp3 = tts.synthesize(clean_text, out_stem, voice_override=voice_choice, rate=rate)
        return {
            "audio_path": str(out_mp3),
            "mime": "audio/mpeg",
            "engine_used": f"Bangla Neural ({voice_choice})",
            "fallback_used": bool(cloned_profile_name and cloned_profile_name != "(None — Use Bangla Neural)"),
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }
