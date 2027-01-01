"""Free Stock Photo, Documentary Media & Audio Providers:
- Unsplash API (HD photos -> Ken Burns clips)
- Wikimedia Commons API (keyless, documentary/educational/news photos)
- Openverse API (keyless, Creative Commons photos & audio)
- Freesound API (royalty-free background music & SFX)
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)

_UA = {"User-Agent": "EdgeAssistantPro/1.0 (https://assistent.edgetec.org; mizanurrahmanedge@outlook.com)"}


class FreeMediaClient:
    """Multi-provider free media fetcher (Unsplash, Wikimedia Commons, Openverse, Freesound)."""

    def __init__(
        self,
        unsplash_key: str = "",
        freesound_key: str = "",
        enable_wikimedia: bool = True,
        enable_openverse: bool = True,
        timeout: int = 20,
    ) -> None:
        self._unsplash_key = unsplash_key.strip()
        self._freesound_key = freesound_key.strip()
        self._enable_wikimedia = enable_wikimedia
        self._enable_openverse = enable_openverse
        self._timeout = timeout
        self._used_ids: set[str] = set()

    def fetch_photo(
        self,
        primary: str,
        fallback: str,
        orientation: str,
        dest_img: Path,
        restricted: set[str] | frozenset[str] = frozenset(),
    ) -> tuple[Path | None, dict[str, Any] | None]:
        """Try Unsplash -> Wikimedia Commons -> Openverse to fetch an HD photo for Ken Burns rendering."""
        queries = [q for q in dict.fromkeys((primary.strip(), fallback.strip())) if q]
        for query in queries:
            if self._unsplash_key:
                res = self._fetch_unsplash(query, orientation, dest_img, restricted)
                if res[0]:
                    return res
            if self._enable_wikimedia:
                res = self._fetch_wikimedia(query, dest_img, restricted)
                if res[0]:
                    return res
            if self._enable_openverse:
                res = self._fetch_openverse_image(query, orientation, dest_img, restricted)
                if res[0]:
                    return res
        return None, None

    def fetch_bgm(
        self,
        query: str,
        dest_mp3: Path,
        min_duration: float = 20.0,
    ) -> tuple[Path | None, dict[str, Any] | None]:
        """Fetch royalty-free background music/ambient track from Freesound -> Openverse Audio."""
        clean_q = (query or "ambient cinematic background music").strip()
        if self._freesound_key:
            res = self._fetch_freesound(clean_q, dest_mp3, min_duration=min_duration)
            if res[0]:
                return res
        if self._enable_openverse:
            res = self._fetch_openverse_audio(clean_q, dest_mp3)
            if res[0]:
                return res
        return None, None

    def _fetch_unsplash(
        self,
        query: str,
        orientation: str,
        dest_img: Path,
        restricted: set[str] | frozenset[str],
    ) -> tuple[Path | None, dict[str, Any] | None]:
        try:
            resp = requests.get(
                "https://api.unsplash.com/search/photos",
                headers={**_UA, "Authorization": f"Client-ID {self._unsplash_key}"},
                params={
                    "query": query[:100],
                    "orientation": "portrait" if orientation == "portrait" else "landscape",
                    "per_page": 8,
                    "content_filter": "high",
                },
                timeout=self._timeout,
            )
            resp.raise_for_status()
            results = resp.json().get("results") or []
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Unsplash search failed (%s)", type(exc).__name__)
            return None, None

        for item in results:
            pid = str(item.get("id") or "")
            uid = f"us_{pid}"
            if not pid or uid in self._used_ids or uid in restricted:
                continue
            urls = item.get("urls") or {}
            img_url = urls.get("regular") or urls.get("full") or urls.get("raw")
            if not img_url:
                continue
            try:
                out = dest_img.with_suffix(".jpg")
                self._download(img_url, out)
                self._used_ids.add(uid)
                return out, {
                    "provider": "Unsplash",
                    "id": uid,
                    "query": query,
                    "page": (item.get("links") or {}).get("html", ""),
                    "author": (item.get("user") or {}).get("name", ""),
                }
            except (OSError, requests.RequestException) as exc:
                logger.warning("Unsplash download failed (%s)", type(exc).__name__)
        return None, None

    def _fetch_wikimedia(
        self,
        query: str,
        dest_img: Path,
        restricted: set[str] | frozenset[str],
    ) -> tuple[Path | None, dict[str, Any] | None]:
        try:
            resp = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                headers=_UA,
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": f"filetype:bitmap {query[:90]}",
                    "gsrnamespace": 6,
                    "gsrlimit": 8,
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime|extmetadata",
                    "iiurlwidth": 1920,
                    "format": "json",
                },
                timeout=self._timeout,
            )
            resp.raise_for_status()
            pages = (resp.json().get("query") or {}).get("pages") or {}
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Wikimedia Commons search failed (%s)", type(exc).__name__)
            return None, None

        for page_id, page in pages.items():
            uid = f"wm_{page_id}"
            if uid in self._used_ids or uid in restricted:
                continue
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            mime = str(info.get("mime") or "").lower()
            if mime not in ("image/jpeg", "image/png", "image/webp"):
                continue
            w = int(info.get("width") or 0)
            h = int(info.get("height") or 0)
            if w < 640 or h < 480:
                continue
            img_url = info.get("thumburl") or info.get("url")
            if not img_url:
                continue
            try:
                ext = ".png" if "png" in mime else ".jpg"
                out = dest_img.with_suffix(ext)
                self._download(img_url, out)
                self._used_ids.add(uid)
                return out, {
                    "provider": "Wikimedia Commons",
                    "id": uid,
                    "query": query,
                    "page": info.get("descriptionurl", ""),
                    "license": ((info.get("extmetadata") or {}).get("LicenseShortName") or {}).get("value",""),
                }
            except (OSError, requests.RequestException) as exc:
                logger.warning("Wikimedia Commons download failed (%s)", type(exc).__name__)
        return None, None

    def _fetch_openverse_image(
        self,
        query: str,
        orientation: str,
        dest_img: Path,
        restricted: set[str] | frozenset[str],
    ) -> tuple[Path | None, dict[str, Any] | None]:
        try:
            resp = requests.get(
                "https://api.openverse.org/v1/images/",
                headers=_UA,
                params={
                    "q": query[:100],
                    "aspect_ratio": "tall" if orientation == "portrait" else "wide",
                    "size": "large",
                    "page_size": 8,
                    "mature": "false",
                },
                timeout=self._timeout,
            )
            resp.raise_for_status()
            results = resp.json().get("results") or []
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Openverse image search failed (%s)", type(exc).__name__)
            return None, None

        for item in results:
            oid = str(item.get("id") or "")
            uid = f"ov_{oid[:16]}"
            if not oid or uid in self._used_ids or uid in restricted:
                continue
            img_url = item.get("url") or item.get("thumbnail")
            if not img_url or not re.search(r"\.(jpe?g|png|webp)(\?|$)", img_url, re.I):
                continue
            try:
                out = dest_img.with_suffix(".jpg")
                self._download(img_url, out)
                self._used_ids.add(uid)
                return out, {
                    "provider": "Openverse",
                    "id": uid,
                    "query": query,
                    "page": item.get("foreign_landing_url", ""),
                    "license": item.get("license", ""),
                }
            except (OSError, requests.RequestException) as exc:
                logger.warning("Openverse image download failed (%s)", type(exc).__name__)
        return None, None

    def _fetch_freesound(
        self,
        query: str,
        dest_mp3: Path,
        min_duration: float = 20.0,
    ) -> tuple[Path | None, dict[str, Any] | None]:
        try:
            resp = requests.get(
                "https://freesound.org/apiv2/search/text/",
                headers=_UA,
                params={
                    "query": query[:100],
                    "token": self._freesound_key,
                    "fields": "id,name,duration,previews,url,license",
                    "filter": f"duration:[{int(min_duration)} TO 300]",
                    "page_size": 8,
                    "sort": "rating_desc",
                },
                timeout=self._timeout,
            )
            resp.raise_for_status()
            results = resp.json().get("results") or []
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Freesound search failed (%s)", type(exc).__name__)
            return None, None

        for item in results:
            previews = item.get("previews") or {}
            mp3_url = previews.get("preview-hq-mp3") or previews.get("preview-lq-mp3")
            if not mp3_url:
                continue
            try:
                out = dest_mp3.with_suffix(".mp3")
                self._download(mp3_url, out)
                return out, {
                    "provider": "Freesound",
                    "id": f"fs_{item.get('id')}",
                    "name": item.get("name", ""),
                    "page": item.get("url", ""),
                    "license": item.get("license", ""),
                }
            except (OSError, requests.RequestException) as exc:
                logger.warning("Freesound download failed (%s)", type(exc).__name__)
        return None, None

    def _fetch_openverse_audio(
        self,
        query: str,
        dest_mp3: Path,
    ) -> tuple[Path | None, dict[str, Any] | None]:
        try:
            resp = requests.get(
                "https://api.openverse.org/v1/audio/",
                headers=_UA,
                params={
                    "q": query[:100],
                    "category": "music",
                    "page_size": 6,
                    "mature": "false",
                },
                timeout=self._timeout,
            )
            resp.raise_for_status()
            results = resp.json().get("results") or []
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Openverse audio search failed (%s)", type(exc).__name__)
            return None, None

        for item in results:
            audio_url = item.get("url")
            if not audio_url or not re.search(r"\.(mp3|ogg|wav)(\?|$)", audio_url, re.I):
                continue
            try:
                out = dest_mp3.with_suffix(".mp3")
                self._download(audio_url, out)
                return out, {
                    "provider": "Openverse Audio",
                    "id": f"ova_{str(item.get('id', ''))[:16]}",
                    "name": item.get("title", ""),
                    "page": item.get("foreign_landing_url", ""),
                    "license": item.get("license", ""),
                }
            except (OSError, requests.RequestException) as exc:
                logger.warning("Openverse audio download failed (%s)", type(exc).__name__)
        return None, None

    def _download(self, url: str, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with requests.get(url, headers=_UA, stream=True, timeout=self._timeout) as resp:
            resp.raise_for_status()
            with dest.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if chunk:
                        fh.write(chunk)
        if not dest.exists() or dest.stat().st_size < 1024:
            dest.unlink(missing_ok=True)
            raise IOError(f"Empty or invalid download: {dest}")
