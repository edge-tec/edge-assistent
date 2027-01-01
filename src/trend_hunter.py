"""Daily Viral Topic Discovery & AI Scoring Engine for YouTube and Facebook."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET

import requests
from google import genai
from modules.meter import measured
from google.genai import types

from src.autopilot_store import AutopilotStore, TrendHuntResult

logger = logging.getLogger(__name__)


class ViralTrendHunter:
    """Discovers live trends, merges viewer suggestions & analytics memory, and scores viral potential."""

    FALLBACK_MODELS: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash")

    def __init__(
        self,
        gemini_api_key: str,
        store: AutopilotStore,
        model: str = "gemini-3.5-flash-lite",
        youtube_api_key: str = "",
    ) -> None:
        self._quota_key = gemini_api_key
        self._client = genai.Client(api_key=gemini_api_key, http_options={"retry_options": {"attempts": 1}, "timeout": 30_000})
        self._store = store
        self._model = model
        self._youtube_api_key = youtube_api_key.strip()

    def hunt(
        self,
        niche: str,
        language: str = "Bangla",
        region: str = "BD",
        preferred_format: str = "short",
    ) -> TrendHuntResult:
        """Fetch live trends + accepted viewer suggestions, then score & select the #1 viral topic."""
        google_trends = self._fetch_google_trends(geo=region)
        yt_trends = self._fetch_youtube_trending(region_code=region) if self._youtube_api_key else []
        viewer_suggestions = [s.get("suggestion_summary", "") for s in self._store.get_pending_topic_suggestions()[:5]]
        memory_context = self._store.build_prompt_context()
        mem = self._store.load_memory()
        double_down = mem.get("topics_to_double_down", [])

        prompt = (
            f"You are a senior YouTube & Facebook Viral Growth Strategist.\n"
            f"Channel Niche: {niche}\n"
            f"Target Language: {language}\n"
            f"Target Region: {region}\n"
            f"Preferred Format: {preferred_format}\n\n"
            f"Live Google Trends ({region}): {google_trends[:15] or ['(none fetched)']}\n"
            f"Live YouTube Trending ({region}): {yt_trends[:12] or ['(none fetched)']}\n"
            f"Accepted Viewer Topic Suggestions: {viewer_suggestions or ['(none pending)']}\n"
            f"Past Winning Topic Angles: {double_down or ['(none yet)']}\n"
            f"{memory_context}\n\n"
            f"Task:\n"
            f"1. Propose 5 high-potential video topic ideas tailored specifically for this channel's YouTube & Facebook audience.\n"
            f"2. Blend live trends, accepted viewer suggestions (give them high priority if they fit the niche), "
            f"and evergreen viral psychology (curiosity gap, high shareability, strong 3-second hook).\n"
            f"3. Score each candidate from 0 to 100 on viral_score based on expected CTR, watch-time retention, "
            f"shares, and comment engagement.\n"
            f"4. Write topic titles, hook_angle, and why_viral in {language}.\n"
            f"5. Set selected_topic to the exact topic string of the #1 highest-scoring candidate.\n"
        )

        models = [self._model] + [m for m in self.FALLBACK_MODELS if m != self._model]
        last_err: Exception | None = None
        for model_name in models:
            try:
                response = measured(self._client.models.generate_content, _key=self._quota_key,
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_json_schema=TrendHuntResult.model_json_schema(),
                        temperature=0.8,
                    ),
                )
                if not response.text:
                    raise RuntimeError("Empty response from Gemini Trend Hunter.")
                result = TrendHuntResult.model_validate_json(response.text)
                result.candidates.sort(key=lambda c: c.viral_score, reverse=True)
                if result.candidates and not result.selected_topic:
                    result.selected_topic = result.candidates[0].topic
                return result
            except Exception as exc:
                last_err = exc
                logger.warning("Trend hunt failed with %s: %s", model_name, exc)
                if "404" in str(exc) or "NOT_FOUND" in str(exc):
                    continue
                break

        raise RuntimeError(f"Viral trend hunting failed: {last_err}")

    @staticmethod
    def _fetch_google_trends(geo: str = "BD") -> list[str]:
        """Fetch live daily trending searches from Google Trends RSS (no API key needed)."""
        for region in (geo.upper(), "US"):
            url = f"https://trends.google.com/trending/rss?geo={region}"
            try:
                resp = requests.get(url, timeout=12, headers={"User-Agent": "Mozilla/5.0"})
                if resp.status_code != 200:
                    continue
                root = ET.fromstring(resp.text)
                titles = [
                    elem.text.strip()
                    for elem in root.findall(".//item/title")
                    if elem.text and elem.text.strip()
                ]
                if titles:
                    logger.info("Fetched %d Google Trends for %s.", len(titles), region)
                    return titles[:20]
            except Exception as exc:
                logger.warning("Google Trends RSS fetch failed for %s: %s", region, exc)
        return []

    def _fetch_youtube_trending(self, region_code: str = "BD") -> list[str]:
        """Fetch live YouTube mostPopular videos for the target region via YouTube Data API v3."""
        url = "https://www.googleapis.com/youtube/v3/videos"
        params = {
            "part": "snippet",
            "chart": "mostPopular",
            "regionCode": region_code.upper(),
            "maxResults": 15,
            "key": self._youtube_api_key,
        }
        try:
            resp = requests.get(url, params=params, timeout=12)
            resp.raise_for_status()
            items = resp.json().get("items", [])
            return [it["snippet"]["title"] for it in items if it.get("snippet", {}).get("title")]
        except Exception as exc:
            logger.warning("YouTube trending fetch failed: %s", exc)
            return []
