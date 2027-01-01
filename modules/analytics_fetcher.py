"""Production Analytics Fetcher for YouTube Analytics API v2 and Meta Graph API v21.0."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import requests

from config.settings import Settings
from database.db import VideoBrainDB

logger = logging.getLogger(__name__)

YT_ANALYTICS_SCOPES = ["https://www.googleapis.com/auth/yt-analytics.readonly"]


class AnalyticsFetcher:
    """
    Syncs video performance metrics for all videos published in the last 7 days:
    - YouTube Analytics API v2 (OAuth2 with automatic refresh token persistence to yt_token.json).
      Does NOT request impressions/ctr (unsupported on public v2 endpoint; defaults to 0 / 0.0).
    - Meta Graph API v21.0 using Long-Lived Page Access Token from .env.
    """

    def __init__(self, settings: Settings, db: VideoBrainDB, timeout: int = 20) -> None:
        self._settings = settings
        self._db = db
        self._timeout = timeout

    def sync_recent_videos(self, days: int = 7) -> int:
        """Fetch and store fresh analytics snapshots for all videos published in the last `days` days."""
        recent_videos = self._db.get_videos_published_in_last_days(days=days)
        if not recent_videos:
            logger.info("AnalyticsFetcher: no YouTube/Facebook videos published in the last %d days.", days)
            return 0

        with self._db.connect() as conn:
            accounts = {}
            enabled = set()
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='video_deliveries'").fetchone():
                accounts = {r["video_id"]:r for r in conn.execute("SELECT * FROM video_deliveries")}
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='publishing_accounts'").fetchone():
                enabled = {r[0] for r in conn.execute("SELECT key FROM publishing_accounts WHERE active=1")}
        saved = 0
        for video in recent_videos:
            try:
                fetcher = self
                account = accounts.get(video["id"])
                if account:
                    if account["account"] != "default" and account["account"] not in enabled:
                        continue
                    from modules.video_calendar import account_settings
                    cfg = account_settings(self._settings,account["account"],video["platform"],account["target"])
                    fetcher = AnalyticsFetcher(cfg,self._db,self._timeout)
                metrics: dict[str, Any] | None = None
                if video["platform"] == "youtube":
                    metrics = fetcher.fetch_youtube_analytics(video["platform_video_id"])
                elif video["platform"] == "facebook":
                    metrics = fetcher.fetch_facebook_analytics(video["platform_video_id"])

                if metrics is None:
                    continue

                self._db.insert_analytics_snapshot(
                    video_id=video["id"],
                    impressions=int(metrics["impressions"]),
                    ctr=float(metrics["ctr"]),
                    views=int(metrics["views"]),
                    avg_view_duration_sec=float(metrics["avg_view_duration_sec"]),
                    retention_percent=float(metrics["retention_percent"]),
                    likes=int(metrics["likes"]),
                    comments=int(metrics["comments"]),
                    shares=int(metrics["shares"]),
                )
                saved += 1
                logger.info(
                    "Saved %s snapshot for video_id=%d (%s): views=%d, ctr=%.2f%%, retention=%.2f%%",
                    video["platform"],
                    video["id"],
                    video["platform_video_id"],
                    metrics["views"],
                    metrics["ctr"],
                    metrics["retention_percent"],
                )
            except Exception as exc:
                logger.warning(
                    "Skipping video_id=%d (%s/%s) due to fetch error: %s",
                    video["id"],
                    video["platform"],
                    video["platform_video_id"],
                    type(exc).__name__,
                )

        logger.info("AnalyticsFetcher synced %d/%d recent videos.", saved, len(recent_videos))
        return saved

    # Backward-compatible alias used by main_pipeline.py
    def fetch_due_snapshots(self, min_age_hours: int = 24, max_age_hours: int = 72) -> int:
        days = max(1, (max_age_hours + 23) // 24)
        return self.sync_recent_videos(days=days)

    # ------------------------------------------------------------------
    # YouTube Analytics API v2 (OAuth2 + Auto Token Refresh)
    # ------------------------------------------------------------------
    def _load_youtube_credentials(self) -> Any | None:
        token_path: Path = self._settings.youtube_token_file
        if not token_path.exists():
            logger.warning("YouTube OAuth token file not found at %s; skipping YouTube sync.", token_path)
            return None

        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        creds = Credentials.from_authorized_user_file(str(token_path))
        if creds and creds.expired and creds.refresh_token:
            logger.info("Refreshing expired YouTube OAuth2 token (%s)...", token_path)
            creds.refresh(Request())
            token_path.write_text(creds.to_json(), encoding="utf-8")
        return creds

    def fetch_youtube_analytics(self, video_id: str) -> dict[str, Any] | None:
        """
        Query YouTube Analytics API v2 for a single video.
        Note: impressions and ctr are intentionally NOT requested (unsupported on public v2)
        and default to 0 and 0.0 respectively.
        """
        creds = self._load_youtube_credentials()
        if not creds:
            return None

        from googleapiclient.discovery import build

        yt_analytics = build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)
        end_date = date.today().isoformat()
        start_date = (date.today() - timedelta(days=30)).isoformat()

        report = (
            yt_analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=start_date,
                endDate=end_date,
                metrics="views,averageViewDuration,averageViewPercentage,likes,comments,shares",
                filters=f"video=={video_id}",
            )
            .execute()
        )
        rows = report.get("rows") or []
        if not rows:
            logger.info("No YouTube Analytics v2 rows returned yet for video %s.", video_id)
            return None

        row = rows[0]
        return {
            "impressions": 0,  # Not supported on public YouTube Analytics v2 endpoint
            "ctr": 0.0,
            "views": int(row[0] or 0),
            "avg_view_duration_sec": round(float(row[1] or 0.0), 2),
            "retention_percent": round(float(row[2] or 0.0), 2),
            "likes": int(row[3] or 0),
            "comments": int(row[4] or 0),
            "shares": int(row[5] or 0),
        }

    # ------------------------------------------------------------------
    # Meta Graph API v21.0 (Long-Lived Page Access Token)
    # ------------------------------------------------------------------
    def fetch_facebook_analytics(self, video_id: str) -> dict[str, Any] | None:
        """
        Query Meta Graph API v21.0:
        1. /{video_id}/video_insights -> impressions, views, avg_time_watched, complete_views
        2. /{video_id}?fields=length,likes.summary(true),comments.summary(true),shares
        Safely computes CTR and retention_percent with division-by-zero protection.
        """
        token = self._settings.fb_page_access_token
        if not token:
            logger.warning("FB_PAGE_ACCESS_TOKEN not configured; skipping Facebook video %s.", video_id)
            return None

        # 1. Video Insights
        insights_resp = requests.get(
            f"https://graph.facebook.com/v21.0/{video_id}/video_insights",
            params={
                "metric": (
                    "total_video_impressions,"
                    "total_video_views,"
                    "total_video_avg_time_watched,"
                    "total_video_complete_views"
                ),
                "access_token": token,
            },
            timeout=self._timeout,
        )
        insights_resp.raise_for_status()

        insight_map: dict[str, float] = {}
        for item in insights_resp.json().get("data", []):
            name = item.get("name", "")
            vals = item.get("values") or []
            raw_val = vals[0].get("value") if vals else 0
            if isinstance(raw_val, (int, float)):
                insight_map[name] = float(raw_val)

        # 2. Video Metadata & Social Engagement
        meta_resp = requests.get(
            f"https://graph.facebook.com/v21.0/{video_id}",
            params={
                "fields": "length,likes.summary(true),comments.summary(true),shares",
                "access_token": token,
            },
            timeout=self._timeout,
        )
        meta_resp.raise_for_status()
        meta = meta_resp.json()

        impressions = int(insight_map.get("total_video_impressions", 0))
        views = int(insight_map.get("total_video_views", 0))
        avg_watch_sec = float(insight_map.get("total_video_avg_time_watched", 0.0)) / 1000.0  # ms -> sec
        length_sec = float(meta.get("length") or 0.0)

        likes = int((meta.get("likes") or {}).get("summary", {}).get("total_count") or 0)
        comments = int((meta.get("comments") or {}).get("summary", {}).get("total_count") or 0)
        shares = int((meta.get("shares") or {}).get("count") or 0)

        ctr = (views / impressions * 100.0) if impressions > 0 else 0.0
        retention_percent = min(100.0, (avg_watch_sec / length_sec * 100.0)) if length_sec > 0 else 0.0

        return {
            "impressions": impressions,
            "ctr": round(ctr, 2),
            "views": views,
            "avg_view_duration_sec": round(avg_watch_sec, 2),
            "retention_percent": round(retention_percent, 2),
            "likes": likes,
            "comments": comments,
            "shares": shares,
        }
