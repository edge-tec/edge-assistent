"""Stock video search and download client supporting Pixabay and Pexels with fallbacks."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)

PEXELS_VIDEO_SEARCH_URL = "https://api.pexels.com/videos/search"
PIXABAY_VIDEO_SEARCH_URL = "https://pixabay.com/api/videos/"


class StockFootageFetcher:
    """Searches and downloads free stock video clips from Pixabay or Pexels."""

    def __init__(self, api_key: str, provider: str = "pixabay", timeout: int = 30) -> None:
        self._api_key = api_key
        self._provider = provider.lower().strip()
        self._timeout = timeout
        self._session = requests.Session()
        if self._provider == "pexels":
            self._session.headers.update({"Authorization": api_key})
        self._used_video_ids: set[int] = set()

    def reset_history(self) -> None:
        """Clear used clip IDs between separate pipeline runs."""
        self._used_video_ids.clear()

    def fetch_clip(
        self,
        primary_query: str,
        fallback_query: str,
        orientation: str,
        dest_path: Path,
        min_duration: int = 3,
    ) -> Path | None:
        """
        Search and download a stock video clip for a scene.

        Tries primary_query -> fallback_query -> simplified keyword -> generic backdrop.
        Returns the downloaded file path, or None if unavailable (never raises on missing clips).
        """
        candidate_queries = self._build_query_chain(primary_query, fallback_query)

        for query in candidate_queries:
            try:
                if self._provider == "pixabay":
                    selected = self._search_and_pick_pixabay(query, min_duration=min_duration)
                else:
                    videos = self._search_pexels(query=query, orientation=orientation, per_page=10)
                    selected = self._pick_best_pexels_video(
                        videos, orientation=orientation, min_duration=min_duration
                    )
            except Exception as exc:
                logger.warning("%s search error for '%s': %s", self._provider.title(), query, exc)
                continue

            if not selected:
                continue

            video_id, download_url = selected
            try:
                self._download_file(download_url, dest_path)
                self._used_video_ids.add(video_id)
                logger.info(
                    "Downloaded %s clip %d for query '%s' -> %s",
                    self._provider.title(),
                    video_id,
                    query,
                    dest_path.name,
                )
                return dest_path
            except Exception as exc:
                logger.warning("Failed downloading %s clip %d: %s", self._provider.title(), video_id, exc)
                if dest_path.exists():
                    dest_path.unlink(missing_ok=True)

        logger.warning(
            "No stock footage found on %s for '%s' (fallback '%s'). Will use generated visual fallback.",
            self._provider.title(),
            primary_query,
            fallback_query,
        )
        return None

    @staticmethod
    def _build_query_chain(primary: str, fallback: str) -> list[str]:
        queries: list[str] = []
        for q in (primary.strip(), fallback.strip()):
            if q and q not in queries:
                queries.append(q)
        words = [w for w in primary.strip().split() if len(w) > 3]
        if words and words[0] not in queries:
            queries.append(words[0])
        if "abstract background" not in queries:
            queries.append("abstract background")
        return queries

    # --- Pixabay ---

    def _search_and_pick_pixabay(
        self,
        query: str,
        min_duration: int = 3,
        max_retries: int = 2,
    ) -> tuple[int, str] | None:
        params = {
            "key": self._api_key,
            "q": query[:100],
            "per_page": 10,
            "safesearch": "true",
        }
        hits: list[dict[str, Any]] = []
        for attempt in range(1, max_retries + 1):
            resp = self._session.get(
                PIXABAY_VIDEO_SEARCH_URL,
                params=params,
                timeout=self._timeout,
            )
            if resp.status_code == 429 and attempt < max_retries:
                logger.warning("Pixabay rate limit hit (429). Retrying after backoff...")
                time.sleep(2 * attempt)
                continue
            resp.raise_for_status()
            payload = resp.json()
            hits = payload.get("hits", [])
            break

        if not hits:
            return None

        unused = [h for h in hits if h.get("id") not in self._used_video_ids]
        candidates = unused or hits
        long_enough = [h for h in candidates if (h.get("duration") or 0) >= min_duration]
        pool = long_enough or candidates

        for hit in pool:
            video_id = hit.get("id")
            videos = hit.get("videos") or {}
            # Prefer medium (720p/1080p fast download) or large (1080p), then small
            for tier in ("medium", "large", "small", "tiny"):
                stream = videos.get(tier) or {}
                url = stream.get("url")
                if video_id is not None and url:
                    return int(video_id), str(url)
        return None

    # --- Pexels ---

    def _search_pexels(
        self,
        query: str,
        orientation: str,
        per_page: int = 10,
        max_retries: int = 2,
    ) -> list[dict[str, Any]]:
        params = {
            "query": query,
            "orientation": orientation,
            "per_page": per_page,
            "size": "medium",
        }
        for attempt in range(1, max_retries + 1):
            resp = self._session.get(
                PEXELS_VIDEO_SEARCH_URL,
                params=params,
                timeout=self._timeout,
            )
            if resp.status_code == 429 and attempt < max_retries:
                logger.warning("Pexels rate limit hit (429). Retrying after backoff...")
                time.sleep(2 * attempt)
                continue
            resp.raise_for_status()
            payload = resp.json()
            return payload.get("videos", [])
        return []

    def _pick_best_pexels_video(
        self,
        videos: list[dict[str, Any]],
        orientation: str,
        min_duration: int,
    ) -> tuple[int, str] | None:
        if not videos:
            return None

        unused = [v for v in videos if v.get("id") not in self._used_video_ids]
        candidates = unused or videos
        long_enough = [v for v in candidates if (v.get("duration") or 0) >= min_duration]
        pool = long_enough or candidates

        for video in pool:
            video_id = video.get("id")
            files = video.get("video_files", [])
            best_link = self._select_pexels_stream(files, orientation)
            if video_id is not None and best_link:
                return int(video_id), best_link
        return None

    @staticmethod
    def _select_pexels_stream(files: list[dict[str, Any]], orientation: str) -> str | None:
        mp4_files = [f for f in files if f.get("file_type") == "video/mp4" and f.get("link")]
        if not mp4_files:
            return None

        target_w, target_h = (1080, 1920) if orientation == "portrait" else (1920, 1080)

        def score(file_info: dict[str, Any]) -> tuple[int, int]:
            w = int(file_info.get("width") or 0)
            h = int(file_info.get("height") or 0)
            is_hd = 1 if file_info.get("quality") == "hd" else 0
            dist = abs(w - target_w) + abs(h - target_h)
            return (-is_hd, dist)

        mp4_files.sort(key=score)
        return str(mp4_files[0]["link"])

    def _download_file(self, url: str, dest_path: Path) -> None:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with self._session.get(url, stream=True, timeout=self._timeout) as resp:
            resp.raise_for_status()
            with dest_path.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=1024 * 64):
                    if chunk:
                        fh.write(chunk)
        if not dest_path.exists() or dest_path.stat().st_size == 0:
            raise IOError(f"Downloaded file is empty: {dest_path}")
