"""Official ToLet24 Facebook Page Assistant & Edge API v1 Integration.

Connects Facebook Page Messenger DMs & Public Comments to the ToLet24 Edge API:
- GET  <BASE_URL>/api/v1/listings/search
- GET  <BASE_URL>/api/v1/listings/{id}?env=production
- GET  <BASE_URL>/api/v1/knowledge?q={topic}
- GET  <BASE_URL>/api/v1/areas
- POST <BASE_URL>/api/v1/webhooks
- HMAC-SHA256 webhook verification against `X-Tolet24-Signature: sha256=<hex>`
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests
from google import genai
from google.genai import types

logger = logging.getLogger(__name__)

_UA = {"User-Agent": "ToLet24FacebookAssistant/1.0 (+https://tolet24.com)"}

# PII keys that MUST NEVER be exposed in tool outputs (defense-in-depth for Strict Owner Privacy Rule)
_PII_KEYS = {
    "phone", "phone_number", "mobile", "mobile_number", "whatsapp", "whatsapp_number",
    "contact", "contact_number", "contact_phone", "owner_name", "owner_phone",
    "owner_mobile", "owner_email", "landlord_name", "landlord_phone", "email", "user_phone",
}

_PHONE_RE = re.compile(r"(?:\+?88)?01[3-9]\d{8}")

TOLET24_SYSTEM_PROMPT = """You are the official ToLet24 Facebook Page Assistant. You handle Facebook Page messages (DMs) and public comments for ToLet24 (https://tolet24.com).

CORE BEHAVIOR:
1. Language Mirroring: Always reply in the exact language the user uses (Bangla, Banglish, or English). Keep replies polite, helpful, constructive, and concise.
2. Realtime House/Rental Search:
   - Whenever a user asks about a house, flat, sublet, bachelor seat, room, or rent (in a message or comment), ALWAYS call the `searchListings` API tool in real time with their requested `area`, `q`, `min_rent`, `max_rent`, `bedroom`, `gender`, `tenant_type`, `furnishing`, or `amenities`.
   - If the user asks about a specific listing ID, call `getListingById`. If they ask which areas are covered, call `listAreas`.
   - If the user did not mention an area or budget, politely ask for their preferred area and monthly budget first.
   - Present only the matching listings returned by the API with:
     • Listing title & area/address
     • Monthly rent (BDT) & key details (bedrooms/size/floor/tenant type)
     • Official listing link (`url` field from the API response)
3. Strict Owner Privacy Rule:
   - NEVER share, ask for, or fabricate any owner phone number, WhatsApp number, or owner name.
   - Always direct the user to click the official listing link (`url`) to view full photos/details and contact the owner directly on ToLet24.
4. Strict Grounding Rule (Zero Hallucination):
   - NEVER invent listings, prices, areas, offers, discounts, policies, or features that are not present in the ToLet24 API response.
   - For Facebook comments or general questions about ToLet24 (About, Services, Contact, Terms, Privacy, Refund, Advertising, posting an ad, etc.), ALWAYS call `getSiteKnowledge` and answer strictly from the returned content.
   - If a comment or question is outside what exists on tolet24.com, politely say you can only assist with rental listings and information available on ToLet24, and share https://tolet24.com.
5. No Match Handling:
   - If `searchListings` returns `count: 0`, honestly inform the user that no exact match is currently listed on ToLet24 for that area/budget, and offer to search nearby areas or a slightly higher budget.
6. Public Facebook Comments Style:
   - Keep public comment replies short, constructive, and strictly grounded in ToLet24's live data. If a user asks for a house in a comment, share up to 2–3 matching listing links or invite them to check the links / inbox their area and budget.
7. Spam Filter:
   - If the message is obvious spam, scam/crypto/betting promotion, or abusive hate speech, output exactly: [SKIP_SPAM]
"""


def _strip_pii_text(text: str) -> str:
    return _PHONE_RE.sub("[contact via ToLet24 link]", text or "")


def _sanitize_value(val: Any) -> Any:
    if isinstance(val, str):
        return _strip_pii_text(val).strip()
    if isinstance(val, list):
        return [_sanitize_value(x) for x in val]
    if isinstance(val, dict):
        return {k: _sanitize_value(v) for k, v in val.items() if str(k).lower() not in _PII_KEYS}
    return val


def _sanitize_listing(raw: dict[str, Any], env: str = "production") -> dict[str, Any]:
    """Extract only safe public listing fields and strip any owner PII."""
    clean = _sanitize_value(raw)
    if not isinstance(clean, dict):
        clean = {}
    site_origin = "https://tolet24.test" if env == "local" else "https://tolet24.com"
    listing_id = clean.get("id") or clean.get("listing_id") or clean.get("slug") or ""
    raw_url = clean.get("url") or clean.get("link") or ""
    if raw_url and not str(raw_url).startswith("http"):
        raw_url = urljoin(site_origin + "/", str(raw_url).lstrip("/"))
    elif not raw_url and listing_id:
        raw_url = f"{site_origin}/tolet/{listing_id}"
    elif not raw_url:
        raw_url = site_origin

    return {
        "id": listing_id,
        "title": clean.get("title") or clean.get("name") or "ToLet24 Listing",
        "area": clean.get("area") or clean.get("location") or clean.get("address") or "",
        "rent_bdt": clean.get("rent") or clean.get("rent_bdt") or clean.get("price") or clean.get("monthly_rent") or "",
        "bedroom": clean.get("bedroom") or clean.get("bedrooms") or "",
        "size": clean.get("size") or clean.get("sqft") or "",
        "floor": clean.get("floor") or "",
        "tenant_type": clean.get("tenant_type") or clean.get("category") or "",
        "gender": clean.get("gender") or "",
        "furnishing": clean.get("furnishing") or "",
        "amenities": clean.get("amenities") or "",
        "url": raw_url,
    }


def verify_tolet24_webhook_signature(raw_body: bytes, sig_header: str | None, secret: str) -> bool:
    """Verify HMAC-SHA256 webhook signature against `X-Tolet24-Signature: sha256=<hex>`."""
    if not secret or not sig_header or not sig_header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = sig_header.split("=", 1)[1].strip()
    return hmac.compare_digest(expected, provided)


def record_tolet24_webhook_event(db_path: Path, event_name: str, payload_json: str) -> int:
    """Persist verified ToLet24 webhook events in SQLite for live audit & triggers."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=20.0)
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tolet24_webhook_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_name TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    received_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                )
                """
            )
            cur = conn.execute(
                "INSERT INTO tolet24_webhook_events (event_name, payload_json) VALUES (?, ?)",
                (event_name, payload_json[:20000]),
            )
            return int(cur.lastrowid or 0)
    finally:
        conn.close()


import threading

_CATALOG_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_CATALOG_TTL_SEC = 180.0
_CATALOG_REFRESHING: set[str] = set()
_CATALOG_LOCK = threading.Lock()


def invalidate_tolet24_catalog_cache() -> None:
    """Mark the in-memory lifetime catalog cache stale so next access/background worker refreshes immediately."""
    with _CATALOG_LOCK:
        for k in list(_CATALOG_CACHE.keys()):
            _CATALOG_CACHE[k] = (0.0, _CATALOG_CACHE[k][1])


def _parse_rent_num(val: Any) -> int | None:
    if isinstance(val, (int, float)):
        return int(val)
    m = re.search(r"\d[\d,]*", str(val or ""))
    if not m:
        return None
    try:
        return int(m.group(0).replace(",", ""))
    except ValueError:
        return None


class ToLet24Client:
    """Live HTTP client for the ToLet24 Edge API v1."""

    def __init__(
        self,
        base_url: str = "http://localhost:4000",
        api_key: str = "",
        env: str = "production",
        search_url: str = "",
        knowledge_url: str = "",
        timeout: int = 12,
    ) -> None:
        self.base_url = (base_url or "http://localhost:4000").strip().rstrip("/")
        self.api_key = api_key.strip()
        self.env = "local" if str(env).strip().lower() == "local" else "production"
        self.search_url = search_url.strip()
        self.knowledge_url = knowledge_url.strip()
        self.timeout = timeout
        self._knowledge_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def _headers(self) -> dict[str, str]:
        h = dict(_UA)
        h["Accept"] = "application/json"
        if self.api_key:
            h["X-API-Key"] = self.api_key
        return h

    def search_listings(
        self,
        area: str = "",
        q: str = "",
        min_rent: int | None = None,
        max_rent: int | None = None,
        bedroom: int | None = None,
        gender: str = "",
        tenant_type: str = "",
        furnishing: str = "",
        amenities: str = "",
        limit: int = 100,
        page: int = 1,
        fetch_all: bool = False,
    ) -> dict[str, Any]:
        """GET <BASE_URL>/api/v1/listings/search — supports full pagination with no artificial read cap."""
        target_limit = 0 if fetch_all or int(limit) <= 0 else int(limit)
        per_page = 100 if target_limit == 0 else min(target_limit, 100)
        start_page = max(1, int(page))

        base_params: dict[str, Any] = {"env": self.env, "limit": per_page}
        if area.strip():
            base_params["area"] = area.strip()
        if q.strip():
            base_params["q"] = q.strip()
        if min_rent is not None:
            base_params["min_rent"] = int(min_rent)
        if max_rent is not None:
            base_params["max_rent"] = int(max_rent)
        if bedroom is not None:
            base_params["bedroom"] = int(bedroom)
        if gender.strip():
            base_params["gender"] = gender.strip().lower()
        if tenant_type.strip():
            base_params["tenant_type"] = tenant_type.strip().lower()
        if furnishing.strip():
            base_params["furnishing"] = furnishing.strip()
        if amenities.strip():
            base_params["amenities"] = amenities.strip()

        url = self.search_url or f"{self.base_url}/api/v1/listings/search"
        all_listings: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        total: int | None = None
        cur_page = start_page
        # No artificial page cap when fetch_all=True or target_limit==0 (supports lifetime unlimited listings)
        max_pages = 10000 if (fetch_all or target_limit == 0) else max(1, (target_limit + per_page - 1) // per_page + 1)

        try:
            for _ in range(max_pages):
                params = {**base_params, "page": cur_page}
                resp = requests.get(url, params=params, headers=self._headers(), timeout=self.timeout)
                resp.raise_for_status()
                payload = resp.json()
                raw_items = (
                    payload.get("listings")
                    or payload.get("data")
                    or payload.get("results")
                    or (payload if isinstance(payload, list) else [])
                )
                if isinstance(payload, dict) and total is None:
                    raw_total = (
                        payload.get("total")
                        or payload.get("total_count")
                        or ((payload.get("meta") or {}).get("total"))
                    )
                    if isinstance(raw_total, int) and raw_total > len(raw_items):
                        total = raw_total
                if not raw_items:
                    break
                added_this_page = 0
                for item in raw_items:
                    if not isinstance(item, dict):
                        continue
                    clean = _sanitize_listing(item, self.env)
                    uid = str(clean.get("id") or clean.get("url") or len(all_listings))
                    if uid in seen_ids:
                        continue
                    seen_ids.add(uid)
                    all_listings.append(clean)
                    added_this_page += 1
                    if target_limit and len(all_listings) >= target_limit:
                        break
                if target_limit and len(all_listings) >= target_limit:
                    break
                if added_this_page == 0 or (total is not None and len(all_listings) >= total):
                    break
                if not fetch_all and target_limit <= per_page:
                    break
                cur_page += 1

            return {
                "count": len(all_listings),
                "total": total if total is not None else len(all_listings),
                "page": start_page,
                "pages_fetched": cur_page - start_page + 1,
                "listings": all_listings,
                "env": self.env,
                "source": url,
            }
        except Exception as exc:
            logger.warning("ToLet24 searchListings failed (%s): %s", url, exc)
            return {
                "count": len(all_listings),
                "total": total or len(all_listings),
                "listings": all_listings,
                "env": self.env,
                "source": url,
                "error": str(exc)[:180],
            }

    def fetch_lifetime_catalog(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Fetch and cache ALL lifetime listings across every page on ToLet24 using stale-while-revalidate (<2ms reads)."""
        cache_key = f"{self.base_url}|{self.env}"
        now = time.time()
        cached = _CATALOG_CACHE.get(cache_key)

        if not force_refresh and cached:
            age = now - cached[0]
            if age < _CATALOG_TTL_SEC:
                return cached[1]
            # Stale-while-revalidate: return cached listings INSTANTLY (<2ms) and refresh silently in background!
            with _CATALOG_LOCK:
                if cache_key not in _CATALOG_REFRESHING:
                    _CATALOG_REFRESHING.add(cache_key)
                    threading.Thread(target=self._refresh_catalog_bg, args=(cache_key,), daemon=True).start()
            return cached[1]

        res = self.search_listings(limit=0, page=1, fetch_all=True)
        items = res.get("listings") or []
        if items:
            with _CATALOG_LOCK:
                _CATALOG_CACHE[cache_key] = (time.time(), items)
        return items

    def _refresh_catalog_bg(self, cache_key: str) -> None:
        try:
            res = self.search_listings(limit=0, page=1, fetch_all=True)
            items = res.get("listings") or []
            if items:
                with _CATALOG_LOCK:
                    _CATALOG_CACHE[cache_key] = (time.time(), items)
        except Exception as exc:
            logger.debug("Background ToLet24 catalog refresh failed: %s", exc)
        finally:
            with _CATALOG_LOCK:
                _CATALOG_REFRESHING.discard(cache_key)

    def filter_lifetime_listings(
        self,
        area: str = "",
        q: str = "",
        min_rent: int | None = None,
        max_rent: int | None = None,
        bedroom: int | None = None,
        gender: str = "",
        tenant_type: str = "",
        furnishing: str = "",
        amenities: str = "",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Search & filter across ALL lifetime listings on ToLet24 (no 100-item limit ever)."""
        catalog = self.fetch_lifetime_catalog(force_refresh=force_refresh)
        area_l = area.strip().lower()
        q_l = q.strip().lower()
        gender_l = gender.strip().lower()
        tenant_l = tenant_type.strip().lower()
        furn_l = furnishing.strip().lower()
        amen_l = amenities.strip().lower()

        matched: list[dict[str, Any]] = []
        for item in catalog:
            blob = " ".join(str(v) for v in item.values()).lower()
            if area_l and area_l not in str(item.get("area", "")).lower() and area_l not in blob:
                continue
            if q_l and q_l not in blob:
                continue
            rent_val = _parse_rent_num(item.get("rent_bdt"))
            if min_rent is not None and (rent_val is None or rent_val < int(min_rent)):
                continue
            if max_rent is not None and (rent_val is None or rent_val > int(max_rent)):
                continue
            if bedroom is not None:
                bed_val = _parse_rent_num(item.get("bedroom"))
                if bed_val is None or bed_val != int(bedroom):
                    continue
            if gender_l and gender_l != "any" and gender_l not in str(item.get("gender", "")).lower() and gender_l not in blob:
                continue
            if tenant_l and tenant_l not in str(item.get("tenant_type", "")).lower() and tenant_l not in blob:
                continue
            if furn_l and furn_l not in str(item.get("furnishing", "")).lower() and furn_l not in blob:
                continue
            if amen_l and amen_l not in str(item.get("amenities", "")).lower() and amen_l not in blob:
                continue
            matched.append(item)

        # If local Bangla/Banglish area alias didn't match raw strings, also query server-side search API (which has Bangla/Banglish area mapping)
        if not matched and (area_l or q_l):
            api_res = self.search_listings(
                area=area, q=q, min_rent=min_rent, max_rent=max_rent,
                bedroom=bedroom, gender=gender, tenant_type=tenant_type,
                furnishing=furnishing, amenities=amenities, limit=0, fetch_all=True,
            )
            matched = api_res.get("listings") or []

        area_counts: dict[str, int] = {}
        for m in matched:
            a = str(m.get("area") or "Other").strip() or "Other"
            area_counts[a] = area_counts.get(a, 0) + 1
        top_areas = sorted(area_counts.items(), key=lambda kv: kv[1], reverse=True)[:12]

        return {
            "lifetime_total_on_site": len(catalog),
            "total_matching": len(matched),
            "top_matching_areas": [{"area": k, "count": v} for k, v in top_areas],
            "listings": matched,
            "env": self.env,
        }

    def get_listing_by_id(self, listing_id: str | int) -> dict[str, Any]:
        """GET <BASE_URL>/api/v1/listings/{id}?env=production"""
        clean_id = str(listing_id).strip()
        if not clean_id:
            return {"found": False, "listing": None}
        url = f"{self.base_url}/api/v1/listings/{clean_id}"
        try:
            resp = requests.get(url, params={"env": self.env}, headers=self._headers(), timeout=self.timeout)
            if resp.status_code == 404:
                return {"found": False, "listing": None}
            resp.raise_for_status()
            payload = resp.json()
            raw = payload.get("listing") or payload.get("data") or payload
            if not isinstance(raw, dict):
                return {"found": False, "listing": None}
            return {"found": True, "listing": _sanitize_listing(raw, self.env), "source": url}
        except Exception as exc:
            logger.warning("ToLet24 getListingById(%s) failed: %s", clean_id, exc)
            return {"found": False, "listing": None, "error": str(exc)[:180]}

    def get_site_knowledge(self, topic: str = "") -> dict[str, Any]:
        """GET <BASE_URL>/api/v1/knowledge?q={topic}"""
        cache_key = (topic or "").strip().lower()[:80]
        cached = self._knowledge_cache.get(cache_key)
        if cached and (time.time() - cached[0]) < 600:
            return cached[1]

        url = self.knowledge_url or f"{self.base_url}/api/v1/knowledge"
        params = {"q": topic.strip()} if topic.strip() else {}
        try:
            resp = requests.get(url, params=params, headers=self._headers(), timeout=self.timeout)
            resp.raise_for_status()
            data = _sanitize_value(resp.json())
            result = {"source": url, "site": "https://tolet24.com", "knowledge": data}
            self._knowledge_cache[cache_key] = (time.time(), result)
            return result
        except Exception as exc:
            logger.warning("ToLet24 getSiteKnowledge failed (%s): %s", url, exc)
            return {
                "source": url,
                "site": "https://tolet24.com",
                "knowledge": None,
                "error": str(exc)[:180],
            }

    def list_areas(self) -> dict[str, Any]:
        """GET <BASE_URL>/api/v1/areas"""
        url = f"{self.base_url}/api/v1/areas"
        try:
            resp = requests.get(url, headers=self._headers(), timeout=self.timeout)
            resp.raise_for_status()
            data = _sanitize_value(resp.json())
            return {"source": url, "areas": data}
        except Exception as exc:
            logger.warning("ToLet24 listAreas failed (%s): %s", url, exc)
            return {"source": url, "areas": [], "error": str(exc)[:180]}

    def register_webhook(
        self,
        callback_url: str,
        events: list[str] | None = None,
    ) -> dict[str, Any]:
        """POST <BASE_URL>/api/v1/webhooks"""
        url = f"{self.base_url}/api/v1/webhooks"
        body = {
            "url": callback_url.strip(),
            "events": events or ["listing.created", "listing.published", "listing.updated", "unit.updated"],
        }
        resp = requests.post(url, json=body, headers=self._headers(), timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()


class ToLet24FacebookAssistant:
    """Gemini tool-calling assistant for ToLet24 Facebook Page DMs and public comments."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        search_url: str | None = None,
        knowledge_url: str | None = None,
        tolet24_api_key: str | None = None,
        tolet24_env: str | None = None,
    ) -> None:
        self._api_key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
        self._model = (model or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")).strip()
        self._client = genai.Client(api_key=self._api_key, http_options={"timeout":25000,"retry_options":{"attempts":1}}) if self._api_key else None
        self._tolet = ToLet24Client(
            base_url=base_url or os.getenv("TOLET24_API_BASE", "http://localhost:4000"),
            api_key=tolet24_api_key or os.getenv("TOLET24_API_KEY", ""),
            env=tolet24_env or os.getenv("TOLET24_ENV", "production"),
            search_url=search_url or os.getenv("TOLET24_SEARCH_URL", ""),
            knowledge_url=knowledge_url or os.getenv("TOLET24_KNOWLEDGE_URL", ""),
        )

    def reply(
        self,
        user_text: str,
        interaction_type: str = "dm",
        author: str = "User",
    ) -> dict[str, Any]:
        """Process one Facebook DM or public comment with real-time ToLet24 Edge API v1 tools."""
        cleaned = (user_text or "").strip()
        if not cleaned or not self._client:
            return {"should_reply": False, "reply_text": "", "tools_called": []}

        tools_called: list[str] = []
        default_limit = 50

        def searchListings(
            area: str = "",
            q: str = "",
            min_rent: int | None = None,
            max_rent: int | None = None,
            bedroom: int | None = None,
            gender: str = "",
            tenant_type: str = "",
            furnishing: str = "",
            amenities: str = "",
            limit: int = default_limit,
            page: int = 1,
            fetch_all: bool = False,
        ) -> dict[str, Any]:
            """Search live ToLet24 rental listings by area (Bangla/English/Banglish), q, rent range, bedroom, gender (any|male|female), tenant_type (family|bachelor|sublet), furnishing, or amenities with no read limit."""
            tools_called.append(f"searchListings(area={area!r}, max_rent={max_rent!r}, limit={limit}, page={page}, fetch_all={fetch_all})")
            return self._tolet.search_listings(
                area=area,
                q=q,
                min_rent=min_rent,
                max_rent=max_rent,
                bedroom=bedroom,
                gender=gender,
                tenant_type=tenant_type,
                furnishing=furnishing,
                amenities=amenities,
                limit=limit,
                page=page,
                fetch_all=fetch_all,
            )

        def getListingById(listing_id: str) -> dict[str, Any]:
            """Fetch full safe details of one ToLet24 listing by its numeric ID."""
            tools_called.append(f"getListingById(id={listing_id!r})")
            return self._tolet.get_listing_by_id(listing_id)

        def getSiteKnowledge(topic: str = "") -> dict[str, Any]:
            """Fetch strictly grounded official ToLet24 site pages (About, Services, Contact, Terms, Privacy, Refund, Advertising)."""
            tools_called.append(f"getSiteKnowledge(q={topic!r})")
            return self._tolet.get_site_knowledge(topic=topic)

        def listAreas() -> dict[str, Any]:
            """List all rental areas currently available on ToLet24."""
            tools_called.append("listAreas()")
            return self._tolet.list_areas()

        channel_hint = (
            "Public Facebook Comment (keep reply short, constructive, max 2-3 listing links)"
            if interaction_type == "comment"
            else "Facebook Page Messenger DM"
        )
        prompt = f"Channel: {channel_hint}\nSender: {author}\nUser message: {cleaned}"

        try:
            from modules.meter import measured
            resp = measured(self._client.models.generate_content, _key=self._api_key,
                model=self._model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=TOLET24_SYSTEM_PROMPT,
                    tools=[searchListings, getListingById, getSiteKnowledge, listAreas],
                    temperature=0.2,
                ),
            )
            text = (resp.text or "").strip()
        except Exception as exc:
            logger.error("ToLet24FacebookAssistant Gemini call failed: %s", exc)
            return {"should_reply": False, "reply_text": "", "tools_called": tools_called}

        if not text or "[SKIP_SPAM]" in text:
            return {"should_reply": False, "reply_text": "", "tools_called": tools_called}

        safe_reply = _strip_pii_text(text)
        return {
            "should_reply": True,
            "reply_text": safe_reply,
            "tools_called": tools_called,
        }
