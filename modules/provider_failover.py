"""Centralized Multi-API Provider Failover, Circuit Breaker, Health Scoring & Credit/Quota Manager."""

from __future__ import annotations

import json
import logging
import random
import re
from modules import api_quota, gemini_limits
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

import requests

from config.settings import Settings

logger = logging.getLogger("modules.provider_failover")

_HTTP_SESSION = requests.Session()
_DB_LOCK = threading.RLock()


class AllProvidersUnavailableError(RuntimeError):
    """Raised when every compatible AI provider is exhausted, over budget, or circuit-open."""

    def __init__(self, message: str, *, credits_exhausted: bool = False) -> None:
        super().__init__(message)
        self.credits_exhausted = credits_exhausted


class ProviderFailureError(RuntimeError):
    """Structured error classifying why a specific provider call failed."""

    def __init__(self, provider_id: str, category: str, message: str, *, status_code: int = 0) -> None:
        super().__init__(f"[{provider_id}] {category}: {message}")
        self.provider_id = provider_id
        self.category = category
        self.status_code = status_code


@dataclass(frozen=True)
class ManagedProvider:
    id: str
    label: str
    protocol: str  # "openai" | "gemini" | "anthropic"
    base_url: str
    model: str
    api_key: str
    est_cost_per_1k_tokens: float = 0.0
    is_local: bool = False
    capabilities: tuple[str, ...] = ("text", "json")


def classify_http_or_exception(exc: Exception | None = None, status_code: int = 0, body: str = "") -> str:
    """Classify provider failures into actionable categories for circuit-breaking and failover."""
    if isinstance(exc, ProviderFailureError):
        return exc.category
    code = status_code or getattr(exc,"status_code",None) or getattr(exc,"code",None) or getattr(getattr(exc,"response",None),"status_code",None)
    status_code = int(code) if str(code).isdigit() else 0
    low = f"{body} {exc or ''}".lower()
    if status_code == 402 or any(k in low for k in ("insufficient_quota", "insufficient credit", "out of credits", "payment required", "billing", "credit balance")):
        return "credits_exhausted"
    if status_code == 429 or any(k in low for k in ("rate limit", "too many requests", "quota_429", "resource_exhausted", "ratelimited")):
        return "rate_limit"
    if status_code in (401, 403) or any(k in low for k in ("invalid api key", "unauthorized", "permission_denied", "authentication")):
        return "auth_failure"
    if status_code == 404 or any(k in low for k in ("model_not_found", "model unavailable", "not found")):
        return "model_unavailable"
    if status_code in (500, 502, 503, 504, 529) or any(k in low for k in ("overloaded", "service unavailable", "bad gateway", "internal server error")):
        return "service_overload"
    if isinstance(exc, (requests.Timeout, TimeoutError)) or "timed out" in low or "timeout" in low:
        return "timeout"
    if isinstance(exc, (requests.ConnectionError, ConnectionError, OSError)) or any(k in low for k in ("connection", "dns", "network", "unreachable")):
        return "network_failure"
    return "unexpected_error"


class ProviderFailoverManager:
    """
    Centralized AI Provider registry, SQLite health-score & circuit-breaker store,
    credit/spending-limit enforcer, and automatic context-preserving failover router.
    """

    def __init__(self, settings: Settings | None = None, *, executor: Callable[..., str] | None = None) -> None:
        self.settings = settings or Settings()
        self.db_path = Path(self.settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._custom_executor = executor
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with _DB_LOCK:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode = WAL;")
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
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS provider_health (
                    provider_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL DEFAULT '',
                    health_score REAL NOT NULL DEFAULT 100.0,
                    status TEXT NOT NULL DEFAULT 'healthy',
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    cooldown_until REAL NOT NULL DEFAULT 0.0,
                    total_requests INTEGER NOT NULL DEFAULT 0,
                    daily_requests INTEGER NOT NULL DEFAULT 0,
                    monthly_requests INTEGER NOT NULL DEFAULT 0,
                    usage_day TEXT NOT NULL DEFAULT '',
                    usage_month TEXT NOT NULL DEFAULT '',
                    daily_cost_usd REAL NOT NULL DEFAULT 0.0,
                    monthly_cost_usd REAL NOT NULL DEFAULT 0.0,
                    remaining_credits_usd REAL,
                    last_error TEXT NOT NULL DEFAULT '',
                    last_success_at REAL NOT NULL DEFAULT 0.0,
                    updated_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE TABLE IF NOT EXISTS provider_failover_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL DEFAULT '',
                    from_provider TEXT NOT NULL,
                    to_provider TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                );
                """
            )

    def configured_providers(self) -> list[ManagedProvider]:
        """Build ordered list of all configured providers respecting AI_PROVIDER_PRIORITY."""
        cfg = self.settings
        pool: dict[str, ManagedProvider] = {}

        if cfg.all_gemini_keys():
            pool["gemini"] = ManagedProvider(
                "gemini", "Google Gemini", "gemini",
                "https://generativelanguage.googleapis.com/v1beta",
                cfg.gemini_model or "gemini-3.5-flash-lite",
                cfg.active_gemini_key(),
                est_cost_per_1k_tokens=0.00015,
                capabilities=("text", "json", "vision", "audio"),
            )
        if cfg.openai_api_key:
            pool["openai"] = ManagedProvider(
                "openai", "OpenAI", "openai", "https://api.openai.com/v1",
                cfg.openai_model or "gpt-4o-mini", cfg.openai_api_key,
                est_cost_per_1k_tokens=0.0003,
            )
        if cfg.anthropic_api_key:
            pool["anthropic"] = ManagedProvider(
                "anthropic", "Anthropic Claude", "anthropic", "https://api.anthropic.com/v1",
                cfg.anthropic_model or "claude-3-5-haiku-latest", cfg.anthropic_api_key,
                est_cost_per_1k_tokens=0.0008,
            )
        if cfg.deepseek_api_key:
            pool["deepseek"] = ManagedProvider(
                "deepseek", "DeepSeek", "openai", "https://api.deepseek.com/v1",
                cfg.deepseek_model or "deepseek-chat", cfg.deepseek_api_key,
                est_cost_per_1k_tokens=0.0002,
            )
        if cfg.grok_api_key:
            pool["grok"] = ManagedProvider(
                "grok", "xAI Grok", "openai", "https://api.x.ai/v1",
                cfg.grok_model or "grok-3-mini", cfg.grok_api_key,
                est_cost_per_1k_tokens=0.0003,
            )
        if cfg.groq_api_key:
            pool["groq"] = ManagedProvider(
                "groq", "Groq (Free)", "openai", "https://api.groq.com/openai/v1",
                cfg.groq_model or "llama-3.3-70b-versatile", cfg.groq_api_key,
                est_cost_per_1k_tokens=0.0,
            )
        if cfg.cerebras_api_key:
            pool["cerebras"] = ManagedProvider(
                "cerebras", "Cerebras (Free)", "openai", "https://api.cerebras.ai/v1",
                cfg.cerebras_model or "llama-3.3-70b", cfg.cerebras_api_key,
                est_cost_per_1k_tokens=0.0,
            )
        if cfg.openrouter_api_key:
            pool["openrouter"] = ManagedProvider(
                "openrouter", "OpenRouter", "openai", "https://openrouter.ai/api/v1",
                cfg.openrouter_model or "meta-llama/llama-3.3-70b-instruct:free", cfg.openrouter_api_key,
                est_cost_per_1k_tokens=0.0,
            )
        if cfg.mistral_api_key:
            pool["mistral"] = ManagedProvider(
                "mistral", "Mistral AI", "openai", "https://api.mistral.ai/v1",
                cfg.mistral_model or "mistral-small-latest", cfg.mistral_api_key,
                est_cost_per_1k_tokens=0.0002,
            )
        if cfg.hf_api_key:
            pool["huggingface"] = ManagedProvider(
                "huggingface", "Hugging Face", "openai", "https://router.huggingface.co/v1",
                cfg.hf_model or "Qwen/Qwen2.5-72B-Instruct", cfg.hf_api_key,
                est_cost_per_1k_tokens=0.0,
            )
        if cfg.inhouse_llm_enabled and cfg.inhouse_llm_url and cfg.inhouse_llm_model:
            pool["inhouse_ollama"] = ManagedProvider(
                "inhouse_ollama", f"Ollama Local ({cfg.inhouse_llm_model})", "openai",
                cfg.inhouse_llm_url.rstrip("/"), cfg.inhouse_llm_model, "ollama",
                est_cost_per_1k_tokens=0.0, is_local=True,
            )
        if cfg.custom_llm_url and cfg.custom_llm_model:
            pool["custom"] = ManagedProvider(
                "custom", f"Custom AI ({cfg.custom_llm_model})", "openai",
                cfg.custom_llm_url.rstrip("/"), cfg.custom_llm_model, cfg.custom_llm_key or "none",
                est_cost_per_1k_tokens=0.0,
            )

        order = [p.strip().lower() for p in (cfg.ai_provider_priority or "").split(",") if p.strip()]
        primary = (cfg.ai_primary_provider or "gemini").strip().lower()
        if primary and primary in pool:
            order = [primary] + [x for x in order if x != primary]

        ordered: list[ManagedProvider] = []
        seen: set[str] = set()
        for pid in order:
            if pid in pool and pid not in seen:
                ordered.append(pool[pid])
                seen.add(pid)
        for pid, spec in pool.items():
            if pid not in seen:
                ordered.append(spec)
        return ordered

    def _ensure_row(self, conn: sqlite3.Connection, spec: ManagedProvider) -> sqlite3.Row:
        now = time.time()
        day = time.strftime("%Y-%m-%d")
        month = time.strftime("%Y-%m")
        conn.execute(
            """
            INSERT OR IGNORE INTO provider_health (provider_id, label, usage_day, usage_month, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (spec.id, spec.label, day, month, now),
        )
        row = conn.execute("SELECT * FROM provider_health WHERE provider_id = ?", (spec.id,)).fetchone()
        if row["usage_day"] != day:
            conn.execute("UPDATE provider_health SET daily_requests=0, daily_cost_usd=0.0, usage_day=? WHERE provider_id=?", (day, spec.id))
        if row["usage_month"] != month:
            conn.execute("UPDATE provider_health SET monthly_requests=0, monthly_cost_usd=0.0, usage_month=? WHERE provider_id=?", (month, spec.id))
        return conn.execute("SELECT * FROM provider_health WHERE provider_id = ?", (spec.id,)).fetchone()

    def _check_availability_on_conn(self, conn: sqlite3.Connection, spec: ManagedProvider) -> tuple[bool, str, dict[str, Any]]:
        """Check circuit breaker, cooldown expiry (auto-reactivation), and daily/monthly spending budgets on an existing connection."""
        now = time.time()
        row = self._ensure_row(conn, spec)
        if row["status"] in ("circuit_open", "credits_exhausted", "degraded") and row["cooldown_until"] > 0:
            if now < row["cooldown_until"]:
                rem = int(row["cooldown_until"] - now)
                return False, f"{row['status']} (cooldown {rem}s)", dict(row)
            conn.execute(
                "UPDATE provider_health SET status='healthy', cooldown_until=0.0, health_score=MAX(health_score, 65.0), updated_at=? WHERE provider_id=?",
                (now, spec.id),
            )
            row = conn.execute("SELECT * FROM provider_health WHERE provider_id = ?", (spec.id,)).fetchone()

        if not spec.is_local and spec.est_cost_per_1k_tokens > 0:
            if float(row["daily_cost_usd"]) >= float(self.settings.ai_daily_budget_usd):
                return False, "daily_budget_reached", dict(row)
            if float(row["monthly_cost_usd"]) >= float(self.settings.ai_monthly_budget_usd):
                return False, "monthly_budget_reached", dict(row)
        return True, "ok", dict(row)

    def is_provider_available(self, spec: ManagedProvider) -> tuple[bool, str]:
        """Check circuit breaker, cooldown expiry (auto-reactivation), and daily/monthly spending budgets."""
        with self.connect() as conn:
            avail, reason, _ = self._check_availability_on_conn(conn, spec)
            return avail, reason

    def record_success(self, spec: ManagedProvider, est_tokens: int = 800) -> None:
        now = time.time()
        cost = round((est_tokens / 1000.0) * spec.est_cost_per_1k_tokens, 6)
        with self.connect() as conn:
            self._ensure_row(conn, spec)
            conn.execute(
                """
                UPDATE provider_health
                SET health_score = MIN(100.0, health_score + 8.0),
                    status = 'healthy',
                    consecutive_failures = 0,
                    cooldown_until = 0.0,
                    total_requests = total_requests + 1,
                    daily_requests = daily_requests + 1,
                    monthly_requests = monthly_requests + 1,
                    daily_cost_usd = daily_cost_usd + ?,
                    monthly_cost_usd = monthly_cost_usd + ?,
                    last_error = '',
                    last_success_at = ?,
                    updated_at = ?
                WHERE provider_id = ?
                """,
                (cost, cost, now, now, spec.id),
            )

    def record_failure(self, spec: ManagedProvider, category: str, error_text: str, cooldown_override: float | None = None) -> None:
        now = time.time()
        with self.connect() as conn:
            row = self._ensure_row(conn, spec)
            fails = int(row["consecutive_failures"]) + 1
            if cooldown_override is not None:
                cooldown = cooldown_override
            elif category == "credits_exhausted":
                cooldown = 3600.0
            elif category == "auth_failure":
                cooldown = 1800.0
            elif category == "rate_limit":
                cooldown = min(600.0, 20.0 * (2 ** min(fails - 1, 4)))
            else:
                cooldown = min(300.0, 10.0 * (2 ** min(fails - 1, 4)))

            new_status = "credits_exhausted" if category == "credits_exhausted" else ("circuit_open" if fails >= 2 or category in ("auth_failure", "rate_limit") else "degraded")
            penalty = 40.0 if category in ("credits_exhausted", "auth_failure") else 20.0
            conn.execute(
                """
                UPDATE provider_health
                SET health_score = MAX(5.0, health_score - ?),
                    status = ?,
                    consecutive_failures = ?,
                    cooldown_until = ?,
                    last_error = ?,
                    updated_at = ?
                WHERE provider_id = ?
                """,
                (penalty, new_status, fails, now + cooldown, category, now, spec.id),
            )

    def reset_provider(self, provider_id: str) -> None:
        """Manually or automatically restore a recovered provider to healthy status."""
        with self.connect() as conn:
            conn.execute(
                "UPDATE provider_health SET status='healthy', health_score=100.0, consecutive_failures=0, cooldown_until=0.0, last_error='', updated_at=? WHERE provider_id=?",
                (time.time(), provider_id),
            )

    def log_failover(self, task_id: str, from_provider: str, to_provider: str, reason: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO provider_failover_events (task_id, from_provider, to_provider, reason) VALUES (?, ?, ?, ?)",
                (task_id or "", from_provider, to_provider, reason[:240]),
            )

    def _invoke_provider(self, spec: ManagedProvider, prompt: str, system_instruction: str, timeout: tuple[int, int] = (5, 25)) -> str:
        if self._custom_executor is not None:
            return self._custom_executor(spec, prompt, system_instruction)

        if spec.protocol == "gemini":
            from google import genai
            from google.genai import types
            keys = self.settings.all_gemini_keys() or [spec.api_key]
            keys = [key for key in keys if not gemini_limits.remaining(key,spec.model,self.db_path)]
            if not keys:
                raise ProviderFailureError(spec.id,"rate_limit","All keys cooling down")
            last_exc: Exception | None = None
            for index,k in enumerate(keys):
                if index:
                    api_quota.status(self.db_path,reserve=True)
                try:
                    client = genai.Client(api_key=k, http_options={"retry_options": {"attempts": 1}, "timeout": timeout[1] * 1000})
                    resp = client.models.generate_content(
                        model=spec.model,
                        contents=prompt,
                        config=types.GenerateContentConfig(system_instruction=system_instruction, temperature=0.3),
                    )
                    txt = (getattr(resp, "text", None) or "").strip()
                    if txt:
                        return txt
                    raise ProviderFailureError(spec.id, "invalid_response", "Empty Gemini response")
                except Exception as exc:
                    last_exc = exc
                    cat = classify_http_or_exception(exc)
                    if cat == "rate_limit":
                        gemini_limits.note_limit(k, spec.model, getattr(exc,"response",None),
                                                 getattr(exc,"details",None) or str(exc),self.db_path)
                    if cat in ("rate_limit", "credits_exhausted", "auth_failure"):
                        continue
                    raise ProviderFailureError(spec.id, cat, str(exc)) from exc
            raise ProviderFailureError(spec.id, classify_http_or_exception(last_exc), str(last_exc))

        if spec.protocol == "anthropic":
            resp = _HTTP_SESSION.post(
                f"{spec.base_url}/messages",
                headers={
                    "x-api-key": spec.api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": spec.model,
                    "max_tokens": 1200,
                    "system": system_instruction,
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=timeout,
            )
            if resp.status_code >= 400:
                raise ProviderFailureError(spec.id, classify_http_or_exception(status_code=resp.status_code, body=resp.text[:300]), resp.text[:220], status_code=resp.status_code)
            blocks = (resp.json() or {}).get("content") or []
            txt = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict)).strip()
            if not txt:
                raise ProviderFailureError(spec.id, "invalid_response", "Empty Anthropic response")
            return txt

        # OpenAI-compatible protocol (OpenAI, DeepSeek, Grok, Groq, Cerebras, OpenRouter, Mistral, HF, Ollama, Custom)
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if spec.api_key and spec.api_key != "none":
            headers["Authorization"] = f"Bearer {spec.api_key}"
        if spec.id == "openrouter":
            headers["HTTP-Referer"] = self.settings.public_base_url or "https://assistent.edgetec.org"
            headers["X-Title"] = "Edge Assistant Pro"
        resp = _HTTP_SESSION.post(
            f"{spec.base_url}/chat/completions",
            headers=headers,
            json={
                "model": spec.model,
                "messages": [
                    {"role": "system", "content": system_instruction},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.3,
                "max_tokens": 1200,
            },
            timeout=(5, 90) if spec.is_local else timeout,
        )
        if resp.status_code >= 400:
            raise ProviderFailureError(spec.id, classify_http_or_exception(status_code=resp.status_code, body=resp.text[:300]), resp.text[:220], status_code=resp.status_code)
        choices = (resp.json() or {}).get("choices") or []
        txt = str(((choices[0].get("message") or {}).get("content") or "") if choices else "").strip()
        if not txt:
            raise ProviderFailureError(spec.id, "invalid_response", "Empty OpenAI-compatible response")
        return txt

    def execute_with_failover(
        self,
        prompt: str,
        system_instruction: str = "You are Edge Assistant.",
        *,
        task_id: str = "",
        preferred_provider: str = "",
        on_switch: Callable[[str, str, str], None] | None = None,
        max_transient_retries: int = 1,
        output_schema=None,
        before_attempt: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """
        Execute an AI request across all healthy configured providers with context preservation,
        circuit breakers, jittered retries, and automatic failover logging.
        """
        providers = self.configured_providers()
        if output_schema:
            providers = [p for p in providers if "json" in p.capabilities]
            system_instruction += "\nUse this JSON schema: " + json.dumps(output_schema.model_json_schema())
        if preferred_provider:
            providers.sort(key=lambda p: 0 if p.id == preferred_provider else 1)

        if not providers:
            raise AllProvidersUnavailableError("No AI providers are configured.", credits_exhausted=True)

        attempted: list[str] = []
        failed_reasons: list[str] = []
        credits_hit = False
        first_failed_provider = ""
        first_failed_reason = ""

        budget_stop = None
        for spec in providers:
            if budget_stop is not None and not spec.is_local:
                continue
            avail, avail_reason = self.is_provider_available(spec)
            if not avail:
                failed_reasons.append(f"{spec.id}:{avail_reason}")
                if "credits_exhausted" in avail_reason or "budget" in avail_reason:
                    credits_hit = True
                if not first_failed_provider:
                    first_failed_provider = spec.id
                    first_failed_reason = avail_reason
                continue

            if first_failed_provider and on_switch:
                on_switch(first_failed_provider, spec.id, first_failed_reason)

            for attempt in range(max_transient_retries + 1):
                if before_attempt:
                    before_attempt()
                try:
                    if not spec.is_local:
                        api_quota.status(self.db_path, reserve=True)
                    attempted.append(spec.id)
                    text = self._invoke_provider(spec, prompt, system_instruction)
                    if not isinstance(text, str) or not text.strip():
                        raise ProviderFailureError(spec.id,"empty_response","No content")
                    if output_schema:
                        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(),flags=re.I)
                        try:
                            text = output_schema.model_validate_json(text).model_dump_json()
                        except ValueError:
                            raise ProviderFailureError(spec.id,"invalid_response","Schema mismatch") from None
                    self.record_success(spec, est_tokens=max(200, (len(prompt) + len(text)) // 4))
                    if first_failed_provider and first_failed_provider != spec.id:
                        self.log_failover(task_id, first_failed_provider, spec.id, first_failed_reason)
                    return {
                        "ok": True,
                        "text": text,
                        "provider_id": spec.id,
                        "provider_label": spec.label,
                        "model": spec.model,
                        "switched_from": first_failed_provider,
                        "switch_reason": first_failed_reason,
                        "attempted": attempted,
                    }
                except api_quota.BudgetExceeded as exc:
                    budget_stop = exc
                    if not first_failed_provider:
                        first_failed_provider, first_failed_reason = spec.id, "request_budget"
                    break
                except api_quota.BudgetUnavailable:
                    raise
                except Exception as exc:
                    cat = exc.category if isinstance(exc, ProviderFailureError) else classify_http_or_exception(exc)
                    if cat in ("timeout", "network_failure", "service_overload") and attempt < max_transient_retries:
                        time.sleep(min(1.5, 0.25 * (2 ** attempt) + random.uniform(0.05, 0.2)))
                        continue
                    cooldown = None
                    if cat == "rate_limit" and spec.id == "gemini":
                        waits = [gemini_limits.remaining(k, spec.model, self.db_path)
                                 for k in self.settings.all_gemini_keys()]
                        if waits and min(waits)>0:
                            cooldown = min(waits)
                    self.record_failure(spec, cat, cat, cooldown_override=cooldown)
                    failed_reasons.append(f"{spec.id}:{cat}")
                    if cat == "credits_exhausted":
                        credits_hit = True
                    if not first_failed_provider:
                        first_failed_provider = spec.id
                        first_failed_reason = cat
                    break

        if budget_stop is not None:
            raise budget_stop
        raise AllProvidersUnavailableError(
            "All compatible AI providers failed or are cooling down: " + ", ".join(failed_reasons),
            credits_exhausted=credits_hit,
        )

    def get_dashboard_snapshot(self) -> dict[str, Any]:
        """Return live provider health scores, usage, costs, active/backup providers, and failover history."""
        specs = self.configured_providers()
        now = time.time()
        rows: list[dict[str, Any]] = []
        active_provider = ""
        backup_providers: list[str] = []
        with self.connect() as conn:
            for spec in specs:
                avail, reason, row = self._check_availability_on_conn(conn, spec)
                row["available"] = avail
                row["availability_reason"] = reason
                row["model"] = spec.model
                row["is_local"] = spec.is_local
                row["cooldown_remaining_sec"] = max(0, int(row["cooldown_until"] - now))
                rows.append(row)
                if avail:
                    if not active_provider:
                        active_provider = spec.id
                    else:
                        backup_providers.append(spec.id)
            events = [
                dict(r)
                for r in conn.execute("SELECT * FROM provider_failover_events ORDER BY id DESC LIMIT 30").fetchall()
            ]
        return {
            "active_provider": active_provider or "none",
            "backup_providers": backup_providers,
            "daily_budget_usd": self.settings.ai_daily_budget_usd,
            "monthly_budget_usd": self.settings.ai_monthly_budget_usd,
            "providers": rows,
            "failover_history": events,
        }
