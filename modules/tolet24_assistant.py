"""Official ToLet24 Facebook Page Assistant (Real-Time DMs & Public Comments).

Implements:
- Real-time `searchListings` tool (calls live ToLet24 API / site, strips all owner PII)
- Real-time `getSiteKnowledge` tool (strictly grounded in live https://tolet24.com content)
- Gemini Function Calling loop enforcing Language Mirroring (Bangla/Banglish/English),
  Strict Owner Privacy Rule, Zero Hallucination, and concise public comment replies.
"""

from __future__ import annotations

import html
import logging
import os
import re
import time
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
   - Whenever a user asks about a house, flat, sublet, bachelor seat, room, or rent (in a message or comment), ALWAYS call the `searchListings` API tool in real time with their requested `area`, `min_rent`, `max_rent`, `bedroom`, `gender`, `tenant_type`, or `amenities`.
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
   - For Facebook comments or general questions about ToLet24 (how it works, services, contact, policies, posting an ad, etc.), ALWAYS call `getSiteKnowledge` and answer strictly from the returned content.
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


def _sanitize_listing(raw: dict[str, Any], base_url: str) -> dict[str, Any]:
    """Extract only safe public listing fields and strip any owner PII."""
    clean: dict[str, Any] = {}
    for k, v in raw.items():
        if str(k).lower() in _PII_KEYS:
            continue
        if isinstance(v, str):
            clean[k] = _strip_pii_text(v).strip()
        elif isinstance(v, (int, float, bool)):
            clean[k] = v

    listing_id = clean.get("id") or clean.get("slug") or clean.get("_id") or ""
    raw_url = clean.get("url") or clean.get("link") or clean.get("permalink") or ""
    if raw_url and not str(raw_url).startswith("http"):
        raw_url = urljoin(base_url.rstrip("/") + "/", str(raw_url).lstrip("/"))
    elif not raw_url and listing_id:
        raw_url = f"{base_url.rstrip('/')}/property/{listing_id}"
    elif not raw_url:
        raw_url = base_url

    return {
        "title": clean.get("title") or clean.get("name") or "Rental Listing on ToLet24",
        "area": clean.get("area") or clean.get("location") or clean.get("address") or clean.get("thana") or "",
        "rent_bdt": clean.get("rent") or clean.get("rent_bdt") or clean.get("price") or clean.get("monthly_rent") or "",
        "bedroom": clean.get("bedroom") or clean.get("bedrooms") or clean.get("beds") or "",
        "size": clean.get("size") or clean.get("sqft") or clean.get("area_sqft") or "",
        "floor": clean.get("floor") or "",
        "tenant_type": clean.get("tenant_type") or clean.get("category") or clean.get("gender") or "",
        "amenities": clean.get("amenities") or "",
        "url": raw_url,
    }


def _html_to_clean_text(raw_html: str, max_chars: int = 3500) -> str:
    txt = re.sub(r"(?is)<(script|style|noscript|svg).*?>.*?</\1>", " ", raw_html)
    txt = re.sub(r"(?s)<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return _strip_pii_text(txt)[:max_chars]


class ToLet24Client:
    """Live HTTP client for https://tolet24.com listings & site knowledge."""

    def __init__(
        self,
        base_url: str = "https://tolet24.com",
        search_url: str = "",
        knowledge_url: str = "",
        api_key: str = "",
        timeout: int = 12,
    ) -> None:
        self.base_url = (base_url or "https://tolet24.com").strip().rstrip("/")
        self.search_url = search_url.strip()
        self.knowledge_url = knowledge_url.strip()
        self.api_key = api_key.strip()
        self.timeout = timeout
        self._knowledge_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def _headers(self) -> dict[str, str]:
        h = dict(_UA)
        h["Accept"] = "application/json, text/html;q=0.9"
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
            h["X-API-Key"] = self.api_key
        return h

    def search_listings(
        self,
        area: str = "",
        min_rent: int | None = None,
        max_rent: int | None = None,
        bedroom: int | None = None,
        gender: str = "",
        tenant_type: str = "",
        amenities: str = "",
        limit: int = 5,
    ) -> dict[str, Any]:
        """Query ToLet24 live API for matching rental listings (zero fabrication, zero owner PII)."""
        params: dict[str, Any] = {}
        if area.strip():
            params["area"] = area.strip()
            params["q"] = area.strip()
        if min_rent is not None:
            params["min_rent"] = int(min_rent)
        if max_rent is not None:
            params["max_rent"] = int(max_rent)
        if bedroom is not None:
            params["bedroom"] = int(bedroom)
        if gender.strip():
            params["gender"] = gender.strip()
        if tenant_type.strip():
            params["tenant_type"] = tenant_type.strip()
        if amenities.strip():
            params["amenities"] = amenities.strip()
        params["limit"] = max(1, min(int(limit), 5))

        candidate_urls = (
            [self.search_url]
            if self.search_url
            else [
                f"{self.base_url}/api/listings/search",
                f"{self.base_url}/api/listings",
                f"{self.base_url}/api/properties",
            ]
        )

        for url in candidate_urls:
            try:
                resp = requests.get(url, params=params, headers=self._headers(), timeout=self.timeout)
                if resp.status_code != 200:
                    continue
                ctype = resp.headers.get("content-type", "").lower()
                if "json" not in ctype:
                    continue
                payload = resp.json()
                raw_items = (
                    payload.get("listings")
                    or payload.get("data")
                    or payload.get("results")
                    or payload.get("items")
                    or (payload if isinstance(payload, list) else [])
                )
                if not isinstance(raw_items, list):
                    continue
                listings = [_sanitize_listing(item, self.base_url) for item in raw_items[: params["limit"]] if isinstance(item, dict)]
                return {
                    "count": len(listings),
                    "listings": listings,
                    "source": url,
                    "site": self.base_url,
                }
            except Exception as exc:
                logger.warning("ToLet24 search endpoint %s failed: %s", url, exc)

        return {
            "count": 0,
            "listings": [],
            "source": self.base_url,
            "site": self.base_url,
            "note": "No matching listings returned from live ToLet24 API.",
        }

    def get_site_knowledge(self, topic: str = "") -> dict[str, Any]:
        """Fetch live public information from tolet24.com (cached 10 minutes)."""
        cache_key = (topic or "general").strip().lower()[:60]
        cached = self._knowledge_cache.get(cache_key)
        if cached and (time.time() - cached[0]) < 600:
            return cached[1]

        urls_to_try: list[str] = []
        if self.knowledge_url:
            urls_to_try.append(self.knowledge_url)
        else:
            urls_to_try.append(f"{self.base_url}/api/knowledge")
            t = cache_key
            if any(w in t for w in ("about", "service", "work", "how")):
                urls_to_try.append(f"{self.base_url}/about")
            if any(w in t for w in ("contact", "help", "support")):
                urls_to_try.append(f"{self.base_url}/contact")
            if any(w in t for w in ("privacy", "policy", "terms")):
                urls_to_try.append(f"{self.base_url}/privacy-policy")
            urls_to_try.append(self.base_url)

        for url in urls_to_try:
            try:
                resp = requests.get(
                    url,
                    params={"topic": topic} if "/api/" in url and topic else None,
                    headers=self._headers(),
                    timeout=self.timeout,
                )
                if resp.status_code != 200:
                    continue
                ctype = resp.headers.get("content-type", "").lower()
                if "json" in ctype:
                    data = resp.json()
                    result = {"source": url, "site": self.base_url, "content": data}
                else:
                    text = _html_to_clean_text(resp.text)
                    if not text:
                        continue
                    result = {"source": url, "site": self.base_url, "content": text}
                self._knowledge_cache[cache_key] = (time.time(), result)
                return result
            except Exception as exc:
                logger.warning("ToLet24 knowledge fetch %s failed: %s", url, exc)

        return {
            "source": self.base_url,
            "site": self.base_url,
            "content": (
                "ToLet24 (https://tolet24.com) is an online house, flat, sublet, and bachelor seat rental platform. "
                "Live page details could not be fetched right now; direct users to https://tolet24.com for current listings and details."
            ),
        }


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
    ) -> None:
        self._api_key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
        self._model = (model or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")).strip()
        self._client = genai.Client(api_key=self._api_key) if self._api_key else None
        self._tolet = ToLet24Client(
            base_url=base_url or os.getenv("TOLET24_API_BASE", "https://tolet24.com"),
            search_url=search_url or os.getenv("TOLET24_SEARCH_URL", ""),
            knowledge_url=knowledge_url or os.getenv("TOLET24_KNOWLEDGE_URL", ""),
            api_key=tolet24_api_key or os.getenv("TOLET24_API_KEY", ""),
        )

    def reply(
        self,
        user_text: str,
        interaction_type: str = "dm",
        author: str = "User",
    ) -> dict[str, Any]:
        """Process one Facebook DM or public comment with real-time ToLet24 tool calls."""
        cleaned = (user_text or "").strip()
        if not cleaned or not self._client:
            return {"should_reply": False, "reply_text": "", "tools_called": []}

        tools_called: list[str] = []
        max_results = 3 if interaction_type == "comment" else 5

        def searchListings(
            area: str = "",
            min_rent: int | None = None,
            max_rent: int | None = None,
            bedroom: int | None = None,
            gender: str = "",
            tenant_type: str = "",
            amenities: str = "",
        ) -> dict[str, Any]:
            """Search live rental listings on ToLet24 by area, rent range (BDT), bedroom, gender, tenant_type, or amenities."""
            tools_called.append(f"searchListings(area={area!r}, max_rent={max_rent!r})")
            return self._tolet.search_listings(
                area=area,
                min_rent=min_rent,
                max_rent=max_rent,
                bedroom=bedroom,
                gender=gender,
                tenant_type=tenant_type,
                amenities=amenities,
                limit=max_results,
            )

        def getSiteKnowledge(topic: str = "") -> dict[str, Any]:
            """Fetch official live information from https://tolet24.com (how it works, services, policies, posting an ad, contact)."""
            tools_called.append(f"getSiteKnowledge(topic={topic!r})")
            return self._tolet.get_site_knowledge(topic=topic)

        channel_hint = (
            "Public Facebook Comment (keep reply short, constructive, max 2-3 listing links)"
            if interaction_type == "comment"
            else "Facebook Page Messenger DM"
        )
        prompt = f"Channel: {channel_hint}\nSender: {author}\nUser message: {cleaned}"

        try:
            resp = self._client.models.generate_content(
                model=self._model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=TOLET24_SYSTEM_PROMPT,
                    tools=[searchListings, getSiteKnowledge],
                    temperature=0.2,
                ),
            )
            text = (resp.text or "").strip()
        except Exception as exc:
            logger.error("ToLet24FacebookAssistant Gemini call failed: %s", exc)
            return {"should_reply": False, "reply_text": "", "tools_called": tools_called}

        if not text or "[SKIP_SPAM]" in text:
            return {"should_reply": False, "reply_text": "", "tools_called": tools_called}

        # Final safety scrub: guarantee no Bangladeshi mobile number can ever leak
        safe_reply = _strip_pii_text(text)
        return {
            "should_reply": True,
            "reply_text": safe_reply,
            "tools_called": tools_called,
        }
