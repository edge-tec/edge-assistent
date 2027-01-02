"""Integration Health Dashboard Engine: One-Click Test All APIs, Quota/Error Monitoring, Retry/Fallback & Bangla Voice Preview."""

from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar


from config.settings import Settings
from modules import api_quota, gemini_limits
from modules.integration_status import SERVICES, DETAIL, integration_status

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
                cause = gemini_limits.category(exc)
                if cause in ("local_limit","quota_unavailable"):
                    raise
                if cause == "quota_429":
                    self.record_event(service, "quota_429", "HTTP 429")
                    break
                if cause=="http_404":
                    break
                if not gemini_limits.transient(exc):
                    self.record_event(service,"error",cause)
                    raise RuntimeError(f"{service} failed ({cause})") from None
                if attempt < max_retries:
                    self.record_event(service, "retry", cause)
                    time.sleep(0.8 * attempt)

        for fb_name, fb_fn in fallback_fns:
            try:
                self.record_event(service, "fallback", f"Switched from {service} -> {fb_name} ({type(last_err).__name__})")
                return fb_fn(), fb_name
            except Exception as fb_exc:
                last_err = fb_exc
                self.record_event(fb_name, "error", type(fb_exc).__name__)

        self.record_event(service, "error", type(last_err).__name__)
        raise RuntimeError(f"{service} failed ({gemini_limits.category(last_err)})") from None

    # ==========================================================================
    # Live Individual Integration Probes (Strict 8s Timeout)
    # ==========================================================================
    def _probe_tts_voice(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        chain = "Cloned Voice → Gemini Studio TTS → Edge Bangla Neural (bn-BD)"
        try:
            from src.voice_cloner import VoiceCloneManager

            vm = VoiceCloneManager(self.settings.voices_dir)
            profiles = vm.list_profiles()
            ms = int((time.perf_counter() - t0) * 1000)
            detail = f"{len(profiles)}টি প্রোফাইল। কণ্ঠ পরীক্ষা করতে বাংলা Voice Preview চালান।"
            return self._row("voice_tts", "Bangla TTS & Voice Clone", "unverified", ms, detail, chain)
        except Exception as exc:
            return self._row("voice_tts", "Bangla TTS & Voice Clone", "unverified", int((time.perf_counter() - t0) * 1000), type(exc).__name__, chain)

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

    def test_all_apis(self) -> dict[str, Any]:
        return self._report(live=True)

    def get_saved_snapshots(self) -> dict[str, Any]:
        return self._report(live=False)

    def _report(self, live):
        snapshot = integration_status(self.settings, live=live)
        rows = []
        stamp = snapshot["checked_at"]
        for name,(label,chain) in SERVICES.items():
            status = snapshot["states"][name]
            detail = DETAIL[status]
            if name == "voice_tts" and status == "connected":
                detail = "বাংলা অডিও পাওয়া গেছে। ক্লোন করা কণ্ঠ আলাদাভাবে পরীক্ষা করুন।"
            if name == "gemini_ai" and status == "access_denied":
                detail += "। API key, project ও model access পরীক্ষা করুন।"
            previous = snapshot.get("previous")
            if previous and status == "unverified":
                stamp_text = datetime.fromtimestamp(previous["checked_at"]).isoformat(timespec="seconds")
                detail += f' · আগের ফল ({stamp_text}) {previous["states"][name]}'
            if name!="gemini_ai" and snapshot["retry_seconds"].get(name):
                detail += f' · {snapshot["retry_seconds"][name]}s'
            if name == "gemini_ai" and snapshot["gemini_retry_seconds"]:
                detail += f' · {snapshot["gemini_retry_seconds"]}s'
            legacy_id = {"gemini_ai":"gemini","youtube_data":"youtube_api","facebook_page":"facebook"}.get(name,name)
            row = self._row(legacy_id,label,status,snapshot["latency_ms"].get(name,0),detail,chain)
            row["checked_at"] = datetime.fromtimestamp(stamp).isoformat(timespec="seconds") if stamp else None
            rows.append(row)
        return dict(self._summarize(rows),checked_at=stamp)

    def _summarize(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        connected = sum(1 for r in rows if r["status"] == "connected")
        unverified = sum(1 for r in rows if r["status"] in ("unverified","network_error","dns_error","tls_error","proxy_error","invalid_response","timeout","websocket_error"))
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
            "health_pct": round((connected / max(1, len(rows) - missing)) * 100),
        }

    def get_quota_and_error_report(self) -> dict[str, Any]:
        """Collect API quota hits, retry/fallback events, and recent log errors."""
        with self.connect() as conn:
            events = [
                dict(r)
                for r in conn.execute("SELECT * FROM api_retry_events ORDER BY id DESC LIMIT 40").fetchall()
            ]
        recent_failures = []
        cutoff=time.time()-86400
        with self.connect() as conn:
            counts=dict(conn.execute("""SELECT event_type,count(*) FROM api_retry_events
                WHERE created_at>=datetime(?,'unixepoch','localtime') GROUP BY event_type""",(cutoff,)))
            quota_hits=counts.get("quota_429",0)
            if conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('ops_call_outcome','ops_usage')").fetchone()[0]==2:
                recent_failures = [dict(row) for row in conn.execute("""
                    SELECT at,model,coalesce(reason,'unknown') AS reason FROM ops_usage
                    LEFT JOIN ops_call_outcome ON ops_usage.id=usage_id
                    WHERE failed=1 AND at>=? ORDER BY ops_usage.id DESC LIMIT 10""", (cutoff,))]
                quota_hits += conn.execute("""SELECT count(*) FROM ops_call_outcome
                    JOIN ops_usage ON ops_usage.id=usage_id
                    WHERE reason='quota_429' AND at>=?""",(cutoff,)).fetchone()[0]

        from modules.gemini_client import model_chain
        try:
            budget=api_quota.status(self.db_path)
        except api_quota.BudgetUnavailable:
            budget=None
        routes=[]
        for model in model_chain(self.settings.gemini_model):
            wait=gemini_limits.remaining(self.settings.gemini_api_key,model,self.db_path)
            state=("missing" if not self.settings.gemini_api_key else "unverified" if budget is None
                   else "local_limit" if budget["retry_seconds"] else "cooldown" if wait else "eligible")
            routes.append(dict(model=model,status=state,retry_seconds=max(wait,(budget or {}).get("retry_seconds",0))))
        # Expose only diagnostic categories. The service log can include payloads.
        log_errors=[]
        log_path=Path(self.settings.log_file)
        if log_path.is_file():
            try:
                with log_path.open("rb") as stream:
                    stream.seek(max(0,log_path.stat().st_size-65536))
                    for line in stream.read().decode(errors="replace").splitlines()[-300:]:
                        if any(word in line for word in ("ERROR","CRITICAL","429","RESOURCE_EXHAUSTED")):
                            log_errors.append(gemini_limits.category(RuntimeError(line)))
            except OSError:
                log_errors=["log_unavailable"]
        log_errors=log_errors[-15:]
        return {
            "recent_failures":recent_failures, "window_hours":24,"request_budget":budget,"model_routes":routes,
            "quota_429_count": quota_hits,
            "fallback_count": counts.get("fallback",0),
            "retry_count": counts.get("retry",0),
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
                    from src.voiceover import VoiceoverGenerator
                    engine = VoiceoverGenerator(gemini_api_key=self.settings.gemini_api_key,
                        provider="cloned", cloned_voice_id=profile.voice_id,
                        speed=1+float(rate.rstrip("%"))/100)
                    synth_path, _ = engine.synthesize(clean_text, out_stem)
                    if synth_path and Path(synth_path).exists() and Path(synth_path).stat().st_size > 500:
                        return {
                            "audio_path": str(synth_path),
                            "mime": "audio/wav" if str(synth_path).endswith(".wav") else "audio/mpeg",
                            "engine_used": f"Cloned Voice ({profile.name})",
                            "fallback_used": False,
                            "latency_ms": int((time.perf_counter() - t0) * 1000),
                        }
            except Exception as exc:
                self.record_event("voice_clone", "fallback", f"Cloned preview fell back to Edge Bangla: {type(exc).__name__}")

        tts = EdgeBanglaTTS(voice=voice_choice, rate=rate)
        out_mp3 = tts.synthesize(clean_text, out_stem, voice_override=voice_choice, rate=rate)
        return {
            "audio_path": str(out_mp3),
            "mime": "audio/mpeg",
            "engine_used": f"Bangla Neural ({voice_choice})",
            "fallback_used": bool(cloned_profile_name and cloned_profile_name != "(None — Use Bangla Neural)"),
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }
