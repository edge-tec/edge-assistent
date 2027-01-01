"""Competitor & Viral Trend Spy (YouTube + Facebook) + Viral Title/Hook/Thumbnail A/B Tester."""

from __future__ import annotations

import logging
import re
import sqlite3
import statistics
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

import requests
from pydantic import BaseModel

from config.settings import Settings
from modules.gemini_client import GeminiBrain


class OutlierInsightItem(BaseModel):
    index: int
    why_viral: str
    bangla_counter_topic: str
    bangla_hook: str


class OutlierAnalysisResponse(BaseModel):
    items: list[OutlierInsightItem]


class ABTestResult(BaseModel):
    winner: str
    score_a: int
    score_b: int
    predicted_ctr_a: str
    predicted_ctr_b: str
    bangla_verdict: str
    improved_super_title: str
    improved_thumbnail_text: str

logger = logging.getLogger("modules.trend_spy")

YT_RSS_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}


class TrendSpyEngine:
    """Tracks competitor channels, detects live outlier videos, and runs Gemini Title/Thumbnail A/B tests."""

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
                CREATE TABLE IF NOT EXISTS competitor_channels (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    platform TEXT NOT NULL DEFAULT 'youtube',
                    name TEXT NOT NULL,
                    channel_ref TEXT NOT NULL UNIQUE,
                    resolved_id TEXT NOT NULL DEFAULT '',
                    niche TEXT NOT NULL DEFAULT '',
                    last_scanned_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS spy_outliers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id INTEGER,
                    platform TEXT NOT NULL DEFAULT 'youtube',
                    channel_name TEXT NOT NULL DEFAULT '',
                    video_title TEXT NOT NULL,
                    video_url TEXT NOT NULL UNIQUE,
                    views INTEGER NOT NULL DEFAULT 0,
                    outlier_score REAL NOT NULL DEFAULT 1.0,
                    why_viral TEXT NOT NULL DEFAULT '',
                    bangla_counter_topic TEXT NOT NULL DEFAULT '',
                    bangla_hook TEXT NOT NULL DEFAULT '',
                    detected_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )

    # ------------------------------------------------------------------
    # Competitor Channel CRUD
    # ------------------------------------------------------------------
    def resolve_youtube_channel_id(self, raw_ref: str) -> tuple[str, str]:
        """Resolve a YouTube UC... ID, @handle, or full channel URL into (channel_id, channel_name)."""
        ref = (raw_ref or "").strip()
        if not ref:
            raise ValueError("Channel handle, URL, or UC... ID is required.")

        # Direct UC channel ID
        uc_match = re.search(r"(UC[a-zA-Z0-9_-]{22})", ref)
        if uc_match:
            cid = uc_match.group(1)
            return cid, ref

        # Build URL for @handle or channel URL
        if ref.startswith("http://") or ref.startswith("https://"):
            url = ref
        elif ref.startswith("@"):
            url = f"https://www.youtube.com/{ref}"
        else:
            url = f"https://www.youtube.com/@{ref}"

        try:
            resp = requests.get(
                url,
                timeout=12,
                headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", "Accept-Language": "en-US,en;q=0.9"},
            )
            html = resp.text
            cid_m = (
                re.search(r'"channelId"\s*:\s*"(UC[a-zA-Z0-9_-]{22})"', html)
                or re.search(r'"externalId"\s*:\s*"(UC[a-zA-Z0-9_-]{22})"', html)
                or re.search(r'youtube\.com/channel/(UC[a-zA-Z0-9_-]{22})', html)
            )
            title_m = re.search(r'<meta property="og:title" content="([^"]+)"', html)
            if cid_m:
                return cid_m.group(1), (title_m.group(1).strip() if title_m else ref)
        except Exception as exc:
            logger.warning("YouTube channel resolution failed for %s: %s", ref, exc)

        return "", ref

    def add_competitor(
        self,
        platform: str,
        channel_ref: str,
        name: str = "",
        niche: str = "",
    ) -> dict[str, Any]:
        plat = "facebook" if (platform or "").strip().lower() == "facebook" else "youtube"
        ref = (channel_ref or "").strip()
        if not ref:
            raise ValueError("Competitor channel/page handle or URL is required.")

        resolved_id = ""
        resolved_name = (name or "").strip()
        if plat == "youtube":
            resolved_id, detected_name = self.resolve_youtube_channel_id(ref)
            if not resolved_name:
                resolved_name = detected_name or ref
        else:
            if not resolved_name:
                resolved_name = ref

        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO competitor_channels (platform, name, channel_ref, resolved_id, niche)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(channel_ref) DO UPDATE SET
                    name = excluded.name,
                    resolved_id = CASE WHEN excluded.resolved_id != '' THEN excluded.resolved_id ELSE competitor_channels.resolved_id END,
                    niche = excluded.niche
                """,
                (plat, resolved_name, ref, resolved_id, niche.strip() or self.settings.channel_niche),
            )
            row = conn.execute(
                "SELECT * FROM competitor_channels WHERE channel_ref = ?",
                (ref,),
            ).fetchone()
            return dict(row) if row else {}

    def list_competitors(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM competitor_channels ORDER BY id DESC").fetchall()
            return [dict(r) for r in rows]

    def delete_competitor(self, comp_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM competitor_channels WHERE id = ?", (int(comp_id),))

    def list_outliers(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM spy_outliers ORDER BY outlier_score DESC, views DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Live Competitor & Outlier Scanning (YouTube RSS + Facebook/BD Trends)
    # ------------------------------------------------------------------
    def _fetch_youtube_rss_videos(self, channel_id: str) -> list[dict[str, Any]]:
        """Fetch latest 15 videos + live view counts via official YouTube Atom XML feed (no quota needed)."""
        resp = requests.get(
            YT_RSS_URL.format(channel_id=channel_id),
            timeout=12,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        items: list[dict[str, Any]] = []
        for entry in root.findall("atom:entry", ATOM_NS):
            title_el = entry.find("atom:title", ATOM_NS)
            link_el = entry.find("atom:link", ATOM_NS)
            vid_el = entry.find("yt:videoId", ATOM_NS)
            stats_el = entry.find(".//media:statistics", ATOM_NS)
            title = (title_el.text or "").strip() if title_el is not None else ""
            url = link_el.attrib.get("href", "") if link_el is not None else ""
            if not url and vid_el is not None and vid_el.text:
                url = f"https://www.youtube.com/watch?v={vid_el.text.strip()}"
            views = int(stats_el.attrib.get("views", "0")) if stats_el is not None else 0
            if title and url:
                items.append({"title": title, "url": url, "views": views})
        return items

    def _fetch_facebook_niche_trends(self, query: str) -> list[dict[str, Any]]:
        """Fetch live viral Bangladesh/Facebook niche headlines via Google News RSS."""
        resp = requests.get(
            "https://news.google.com/rss/search",
            params={"q": f"{query} viral OR reels OR Bangladesh", "hl": "bn", "gl": "BD", "ceid": "BD:bn"},
            timeout=12,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        items: list[dict[str, Any]] = []
        for idx, item in enumerate(root.findall(".//item")[:6]):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if title and link:
                # Velocity score based on recency rank
                items.append({"title": title, "url": link, "views": 0, "rank_score": round(2.4 - idx * 0.2, 2)})
        return items

    def _analyze_outliers_with_gemini(self, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Analyze viral outliers with Gemini or automatic Multi-Provider AI failover (Groq/Grok/Ollama)."""
        if not candidates:
            return candidates

        lines = [
            f"{i + 1}. [{c['platform'].upper()} | {c['channel_name']}] Title: {c['video_title']} | Views: {c['views']} | Outlier: {c['outlier_score']}x"
            for i, c in enumerate(candidates)
        ]
        prompt = (
            "You are a viral Bangladeshi YouTube & Facebook Reels strategist.\n"
            "Analyze these live outlier videos/trends from competitors:\n"
            + "\n".join(lines)
            + "\n\nReturn a JSON object with key 'items' (list matching the exact order above). "
            "Each object MUST have:\n"
            "- index (1-based integer)\n"
            "- why_viral (concise 1-sentence reason in Bangladeshi Bangla why viewers clicked/watched)\n"
            "- bangla_counter_topic (a BETTER, sharper Bangladeshi Bangla video topic to beat this competitor)\n"
            "- bangla_hook (an irresistible 3-second opening Bangla hook sentence)"
        )
        primary_mode = getattr(self.settings, "ai_primary_provider", "gemini") or "gemini"
        if primary_mode == "gemini" and self.settings.gemini_api_key:
            try:
                brain = GeminiBrain(api_key=self.settings.gemini_api_key, model=self.settings.gemini_model, db_path=self.settings.db_path)
                parsed = brain.generate_structured(
                    prompt=prompt,
                    schema=OutlierAnalysisResponse,
                    temperature=0.6,
                )
                by_idx = {int(x.index): x for x in parsed.items}
                for i, c in enumerate(candidates):
                    info = by_idx.get(i + 1)
                    if info:
                        c["why_viral"] = info.why_viral.strip()
                        c["bangla_counter_topic"] = info.bangla_counter_topic.strip()
                        c["bangla_hook"] = info.bangla_hook.strip()
                return candidates
            except Exception as exc:
                logger.warning("Gemini outlier analysis failed, switching to Multi-Provider AI failover: %s", exc)

        # Multi-Provider AI failover (Groq / Grok / Cerebras / OpenRouter / In-House Ollama)
        try:
            import json as _json
            from modules.ai_failover import MultiProviderFailoverEngine
            res = MultiProviderFailoverEngine(self.settings).run_chat_with_tools(
                user_text=prompt + "\n\nReturn ONLY strict valid JSON.",
                system_instruction="You are a viral Bangladeshi video strategist. Output ONLY valid JSON.",
                tools=[],
                history=[],
                preferred_provider_id=primary_mode if primary_mode != "gemini" else "",
                notify_switch=False,
            )
            if res and res[0]:
                m = re.search(r"\{.*\}", res[0], re.S)
                if m:
                    data = _json.loads(m.group(0))
                    for item in (data.get("items") or []):
                        idx = int(item.get("index", 0)) - 1
                        if 0 <= idx < len(candidates):
                            candidates[idx]["why_viral"] = str(item.get("why_viral") or "").strip()
                            candidates[idx]["bangla_counter_topic"] = str(item.get("bangla_counter_topic") or "").strip()
                            candidates[idx]["bangla_hook"] = str(item.get("bangla_hook") or "").strip()
        except Exception as exc:
            logger.warning("Multi-provider outlier analysis skipped: %s", exc)
        return candidates

    def scan_all_competitors(self, max_outliers_per_channel: int = 3) -> dict[str, Any]:
        """Scan all tracked YouTube/Facebook competitors live and persist top outliers into SQLite."""
        competitors = self.list_competitors()
        if not competitors:
            return {"scanned_channels": 0, "new_outliers": [], "message": "কোনো কম্পিটিটর চ্যানেল যোগ করা নেই।"}

        candidates: list[dict[str, Any]] = []
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

        for comp in competitors:
            plat = comp["platform"]
            try:
                if plat == "youtube":
                    cid = comp["resolved_id"]
                    if not cid:
                        cid, _ = self.resolve_youtube_channel_id(comp["channel_ref"])
                    if not cid:
                        continue
                    vids = self._fetch_youtube_rss_videos(cid)
                    if not vids:
                        continue
                    view_vals = [v["views"] for v in vids if v["views"] > 0]
                    baseline = statistics.median(view_vals) if view_vals else 1
                    scored = []
                    for v in vids:
                        ratio = round(v["views"] / max(1, baseline), 2) if v["views"] > 0 else 1.0
                        scored.append(
                            {
                                "channel_id": comp["id"],
                                "platform": "youtube",
                                "channel_name": comp["name"],
                                "video_title": v["title"],
                                "video_url": v["url"],
                                "views": v["views"],
                                "outlier_score": ratio,
                            }
                        )
                    scored.sort(key=lambda x: (x["outlier_score"], x["views"]), reverse=True)
                    candidates.extend(scored[:max_outliers_per_channel])
                else:
                    trends = self._fetch_facebook_niche_trends(comp["name"] or comp["channel_ref"])
                    for t in trends[:max_outliers_per_channel]:
                        candidates.append(
                            {
                                "channel_id": comp["id"],
                                "platform": "facebook",
                                "channel_name": comp["name"],
                                "video_title": t["title"],
                                "video_url": t["url"],
                                "views": 0,
                                "outlier_score": float(t.get("rank_score", 1.8)),
                            }
                        )

                with self.connect() as conn:
                    conn.execute(
                        "UPDATE competitor_channels SET last_scanned_at = ? WHERE id = ?",
                        (now_str, comp["id"]),
                    )
            except Exception as exc:
                logger.warning("Competitor scan failed for %s: %s", comp["name"], exc)

        # Analyze top 8 candidates with Gemini in 1 fast call
        candidates.sort(key=lambda x: (x["outlier_score"], x["views"]), reverse=True)
        top_candidates = self._analyze_outliers_with_gemini(candidates[:8])

        with self.connect() as conn:
            for item in top_candidates:
                conn.execute(
                    """
                    INSERT INTO spy_outliers (
                        channel_id, platform, channel_name, video_title, video_url,
                        views, outlier_score, why_viral, bangla_counter_topic, bangla_hook
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(video_url) DO UPDATE SET
                        views = excluded.views,
                        outlier_score = excluded.outlier_score,
                        why_viral = CASE WHEN excluded.why_viral != '' THEN excluded.why_viral ELSE spy_outliers.why_viral END,
                        bangla_counter_topic = CASE WHEN excluded.bangla_counter_topic != '' THEN excluded.bangla_counter_topic ELSE spy_outliers.bangla_counter_topic END,
                        bangla_hook = CASE WHEN excluded.bangla_hook != '' THEN excluded.bangla_hook ELSE spy_outliers.bangla_hook END,
                        detected_at = datetime('now', 'localtime')
                    """,
                    (
                        item["channel_id"],
                        item["platform"],
                        item["channel_name"],
                        item["video_title"],
                        item["video_url"],
                        int(item["views"]),
                        float(item["outlier_score"]),
                        item.get("why_viral", ""),
                        item.get("bangla_counter_topic", ""),
                        item.get("bangla_hook", ""),
                    ),
                )

        return {
            "scanned_channels": len(competitors),
            "outliers_found": len(top_candidates),
            "outliers": top_candidates,
        }

    # ------------------------------------------------------------------
    # Viral Title, Hook & Thumbnail A/B Tester
    # ------------------------------------------------------------------
    def ab_test_variants(
        self,
        topic: str,
        title_a: str,
        thumb_a: str,
        title_b: str,
        thumb_b: str,
        platform: str = "youtube",
    ) -> dict[str, Any]:
        """Score two Title+Thumbnail/Hook variants and predict the higher-CTR winner in Bangladeshi Bangla."""
        if not self.settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY is required for A/B testing.")

        prompt = (
            f"You are a world-class {platform.upper()} CTR & Viral Growth Director for Bangladeshi audiences.\n"
            f"Core Topic: {topic}\n\n"
            f"VARIANT A:\n- Title/Hook: {title_a}\n- Thumbnail/Visual Idea: {thumb_a or 'Standard visual'}\n\n"
            f"VARIANT B:\n- Title/Hook: {title_b}\n- Thumbnail/Visual Idea: {thumb_b or 'Standard visual'}\n\n"
            "Evaluate curiosity gap, emotional trigger, clarity on mobile screens, and Bangladeshi audience appeal.\n"
            "Return STRICT JSON with:\n"
            '- "winner": "A" or "B"\n'
            '- "score_a": integer 1-100\n'
            '- "score_b": integer 1-100\n'
            '- "predicted_ctr_a": string like "6.2%"\n'
            '- "predicted_ctr_b": string like "8.4%"\n'
            '- "bangla_verdict": 2-3 clear sentences in Bangladeshi Bangla explaining WHY the winner gets higher CTR\n'
            '- "improved_super_title": an even stronger Bangladeshi Bangla title combining the best of A & B\n'
            '- "improved_thumbnail_text": 2-4 punchy Bangla words for the thumbnail overlay'
        )
        brain = GeminiBrain(api_key=self.settings.gemini_api_key, model=self.settings.gemini_model, db_path=self.settings.db_path)
        res = brain.generate_structured(
            prompt=prompt,
            schema=ABTestResult,
            temperature=0.45,
        )
        return res.model_dump()
