"""YouTube & Facebook Analytics collector + Gemini Self-Improving Performance Auditor."""

from __future__ import annotations

import logging
from statistics import median

import requests
from google import genai
from modules.meter import measured
from google.genai import types

from src.autopilot_store import AutopilotStore, PerformanceAudit, VideoMetric

logger = logging.getLogger(__name__)


class AnalyticsAuditor:
    """Pulls YouTube & Facebook video metrics, diagnoses poor performers, and updates AI learning memory."""

    FALLBACK_MODELS: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash")

    def __init__(
        self,
        gemini_api_key: str,
        store: AutopilotStore,
        model: str = "gemini-3.5-flash-lite",
        youtube_api_key: str = "",
        youtube_channel_id: str = "",
        fb_page_id: str = "",
        fb_access_token: str = "",
    ) -> None:
        self._quota_key = gemini_api_key
        self._client = genai.Client(api_key=gemini_api_key, http_options={"retry_options": {"attempts": 1}, "timeout": 30_000})
        self._store = store
        self._model = model
        self._yt_key = youtube_api_key.strip()
        self._yt_channel = youtube_channel_id.strip()
        self._fb_page = fb_page_id.strip()
        self._fb_token = fb_access_token.strip()

    def collect_metrics(self, limit_per_platform: int = 12) -> list[VideoMetric]:
        """Collect recent video performance metrics from configured YouTube and Facebook accounts."""
        metrics: list[VideoMetric] = []
        if self._yt_key and self._yt_channel:
            metrics.extend(self._fetch_youtube_metrics(limit=limit_per_platform))
        if self._fb_page and self._fb_token:
            metrics.extend(self._fetch_facebook_metrics(limit=limit_per_platform))
        return metrics

    def audit_and_learn(
        self,
        metrics: list[VideoMetric],
        niche: str,
        language: str = "Bangla",
    ) -> PerformanceAudit:
        """
        Analyze metrics with Gemini to diagnose why low-performing videos failed,
        identify winning patterns, and persist actionable rules into AutopilotStore.
        """
        if not metrics:
            return PerformanceAudit(
                summary="No YouTube or Facebook video metrics connected yet. Add Channel/Page credentials to enable live audits.",
                top_patterns=[],
                failure_causes=[],
                actionable_rules=[],
                topics_to_avoid=[],
                topics_to_double_down=[],
            )

        views_list = [m.views for m in metrics]
        med_views = median(views_list) if views_list else 0
        sorted_m = sorted(metrics, key=lambda m: (m.views, m.engagement_rate), reverse=True)
        top_half = sorted_m[: max(1, len(sorted_m) // 3)]
        bottom_half = sorted_m[-max(1, len(sorted_m) // 3) :]

        def _fmt(items: list[VideoMetric]) -> str:
            return "\n".join(
                f"- [{m.platform.upper()}] '{m.title}' | Views: {m.views:,} | Impressions: {m.impressions:,} | "
                f"Likes: {m.likes:,} | Comments: {m.comments:,} | Shares: {m.shares:,} | "
                f"Engagement: {m.engagement_rate:.2f}%"
                for m in items
            )

        prompt = (
            f"You are an expert YouTube & Facebook Viral Analytics Consultant.\n"
            f"Channel Niche: {niche}\n"
            f"Report Language: {language}\n"
            f"Channel Median Views: {med_views:,.0f}\n\n"
            f"TOP PERFORMING VIDEOS:\n{_fmt(top_half)}\n\n"
            f"UNDERPERFORMING VIDEOS:\n{_fmt(bottom_half)}\n\n"
            f"Task:\n"
            f"1. Diagnose specifically WHY the underperforming videos had lower views, impressions, clicks, or engagement.\n"
            f"2. Identify the exact winning patterns in the top-performing videos (title structure, emotion, topic, hook).\n"
            f"3. Produce 4-6 crisp, concrete actionable_rules that our automated scriptwriter and trend hunter "
            f"MUST follow on the very next video to maximize CTR, retention, and shares.\n"
            f"4. List topics_to_avoid and topics_to_double_down.\n"
            f"Write the summary, causes, and rules clearly in {language}.\n"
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
                        response_json_schema=PerformanceAudit.model_json_schema(),
                        temperature=0.5,
                    ),
                )
                if not response.text:
                    raise RuntimeError("Empty response from Gemini Analytics Auditor.")
                audit = PerformanceAudit.model_validate_json(response.text)
                self._store.update_from_audit(audit)
                return audit
            except Exception as exc:
                last_err = exc
                logger.warning("Analytics audit failed with %s: %s", model_name, exc)
                if "404" in str(exc) or "NOT_FOUND" in str(exc):
                    continue
                break

        raise RuntimeError(f"Performance audit failed: {last_err}")

    def _fetch_youtube_metrics(self, limit: int = 12) -> list[VideoMetric]:
        """Fetch recent channel uploads and their statistics via YouTube Data API v3."""
        try:
            # 1. Get channel's uploads playlist ID
            ch_resp = requests.get(
                "https://www.googleapis.com/youtube/v3/channels",
                params={"part": "contentDetails", "id": self._yt_channel, "key": self._yt_key},
                timeout=15,
            )
            ch_resp.raise_for_status()
            items = ch_resp.json().get("items", [])
            if not items:
                logger.warning("YouTube channel not found: %s", self._yt_channel)
                return []
            uploads_pl = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

            # 2. Fetch recent video IDs
            pl_resp = requests.get(
                "https://www.googleapis.com/youtube/v3/playlistItems",
                params={"part": "contentDetails", "playlistId": uploads_pl, "maxResults": limit, "key": self._yt_key},
                timeout=15,
            )
            pl_resp.raise_for_status()
            vid_ids = [
                it["contentDetails"]["videoId"]
                for it in pl_resp.json().get("items", [])
                if it.get("contentDetails", {}).get("videoId")
            ]
            if not vid_ids:
                return []

            # 3. Fetch full statistics
            vid_resp = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "snippet,statistics", "id": ",".join(vid_ids), "key": self._yt_key},
                timeout=15,
            )
            vid_resp.raise_for_status()

            out: list[VideoMetric] = []
            for v in vid_resp.json().get("items", []):
                stats = v.get("statistics", {})
                snip = v.get("snippet", {})
                views = int(stats.get("viewCount") or 0)
                likes = int(stats.get("likeCount") or 0)
                comments = int(stats.get("commentCount") or 0)
                eng = ((likes + comments) / max(1, views)) * 100.0
                out.append(
                    VideoMetric(
                        platform="youtube",
                        video_id=v["id"],
                        title=snip.get("title", "Untitled"),
                        published_at=snip.get("publishedAt", ""),
                        views=views,
                        likes=likes,
                        comments=comments,
                        engagement_rate=round(eng, 2),
                    )
                )
            return out
        except Exception as exc:
            logger.warning("YouTube metrics fetch failed: %s", exc)
            return []

    def _fetch_facebook_metrics(self, limit: int = 12) -> list[VideoMetric]:
        """Fetch recent Facebook Page videos and engagement stats via Graph API."""
        try:
            url = f"https://graph.facebook.com/v21.0/{self._fb_page}/videos"
            params = {
                "fields": "id,title,description,created_time,views,likes.summary(true),comments.summary(true),shares",
                "limit": limit,
                "access_token": self._fb_token,
            }
            resp = requests.get(url, params=params, timeout=15)
            resp.raise_for_status()
            out: list[VideoMetric] = []
            for item in resp.json().get("data", []):
                views = int(item.get("views") or 0)
                likes = int((item.get("likes") or {}).get("summary", {}).get("total_count") or 0)
                comments = int((item.get("comments") or {}).get("summary", {}).get("total_count") or 0)
                shares = int((item.get("shares") or {}).get("count") or 0)
                title = item.get("title") or (item.get("description") or "")[:80] or f"FB Video {item['id']}"
                eng = ((likes + comments + shares) / max(1, views)) * 100.0
                out.append(
                    VideoMetric(
                        platform="facebook",
                        video_id=item["id"],
                        title=title,
                        published_at=item.get("created_time", ""),
                        views=views,
                        likes=likes,
                        comments=comments,
                        shares=shares,
                        impressions=views,
                        engagement_rate=round(eng, 2),
                    )
                )
            return out
        except Exception as exc:
            logger.warning("Facebook metrics fetch failed: %s", exc)
            return []
