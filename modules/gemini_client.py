"""Shared Google Gemini structured JSON helper with retries and 404 model fallback."""

from __future__ import annotations

import logging
import time
from typing import Callable, TypeVar

from google import genai
from modules.meter import measured
from modules import gemini_limits, api_quota
from google.genai import types
from pydantic import BaseModel

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
)


def model_chain(primary):
    return list(dict.fromkeys(m.strip().removeprefix("models/") for m in (primary,*FALLBACK_MODELS) if m.strip()))


class GeminiBrain:
    """Resilient wrapper around google-genai for structured JSON generation with multi-key auto-rotation."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        timeout_ms: int = 35_000,
        *,
        db_path=None,
        api_keys: list[str] | None = None,
    ) -> None:
        import os
        import re

        raw_pool: list[str] = []
        if api_keys:
            raw_pool.extend(api_keys)
        if api_key:
            raw_pool.extend(re.split(r"[\s,;]+", api_key.strip()))
        # Also include GEMINI_API_KEYS backup pool when running with the configured primary key
        env_primary = os.getenv("GEMINI_API_KEY", "").strip()
        env_backups = os.getenv("GEMINI_API_KEYS", "").strip()
        if env_backups and api_key.strip() and api_key.strip() == env_primary:
            raw_pool.extend(re.split(r"[\s,;]+", env_backups))

        deduped: list[str] = []
        for k in raw_pool:
            clean = k.strip()
            if clean and clean not in deduped:
                deduped.append(clean)

        if not deduped:
            raise ValueError("GEMINI_API_KEY is required.")
        self._db_path = db_path
        self._timeout_ms = timeout_ms
        self._api_keys = deduped
        self._quota_key = deduped[0]
        self._client = genai.Client(api_key=deduped[0], http_options={"retry_options": {"attempts": 1}, "timeout": timeout_ms})
        self._extra_clients: dict[str, genai.Client] = {}
        self._model = model.strip() or "gemini-3.5-flash-lite"

    def _client_for(self, key: str) -> genai.Client:
        if key == self._api_keys[0]:
            return self._client
        client = self._extra_clients.get(key)
        if client is None:
            client = genai.Client(api_key=key, http_options={"retry_options": {"attempts": 1}, "timeout": self._timeout_ms})
            self._extra_clients[key] = client
        return client

    def generate_structured(
        self,
        prompt: str | list[str | types.Part],
        schema: type[T],
        system_instruction: str | None = None,
        temperature: float = 0.7,
        max_retries: int = 2,
        *,
        before_request: Callable[[], None] | None = None,
        switch_on_quota: bool = False,
    ) -> T:
        """Call Gemini with Pydantic JSON schema enforcement, automatic retries, 404 fallback, and multi-key rotation."""
        models = model_chain(self._model)
        last_err: Exception | None = None

        for key_idx, active_key in enumerate(self._api_keys):
            client = self._client_for(active_key)
            quota_key = self._quota_key if key_idx == 0 else active_key
            has_next_key = (key_idx + 1) < len(self._api_keys)
            quota_failures = 0
            transient_failures = 0
            rotate_to_next_key = False

            for model_name in models:
                if rotate_to_next_key:
                    break
                for attempt in range(1, max_retries + 1):
                    # Budget/stop callbacks must propagate, never trigger a model retry.
                    wait = gemini_limits.remaining(quota_key, model_name, path=self._db_path) if before_request else 0
                    if before_request and not wait:
                        before_request()
                    try:
                        if wait:
                            raise gemini_limits.RateLimited(wait)
                        config_kwargs: dict = {
                            "response_mime_type": "application/json",
                            "response_json_schema": schema.model_json_schema(),
                            "temperature": temperature,
                        }
                        if system_instruction:
                            config_kwargs["system_instruction"] = system_instruction

                        response = measured(
                            client.models.generate_content,
                            _key=quota_key,
                            _db_path=self._db_path,
                            _route="retry" if attempt > 1 else "fallback" if (model_name != models[0] or key_idx > 0) else "",
                            model=model_name,
                            contents=prompt,
                            config=types.GenerateContentConfig(**config_kwargs),
                        )
                        if not response.text:
                            raise RuntimeError(f"Empty response from Gemini model {model_name}.")
                        return schema.model_validate_json(response.text)
                    except (api_quota.BudgetExceeded, api_quota.BudgetUnavailable):
                        raise
                    except Exception as exc:
                        last_err = exc
                        cause = gemini_limits.category(exc)
                        logger.warning(
                            "Gemini call failed on %s (key #%d, attempt %d/%d): %s",
                            model_name,
                            key_idx + 1,
                            attempt,
                            max_retries,
                            cause,
                        )
                        if isinstance(exc, gemini_limits.RateLimited):
                            quota_failures += 1
                            if has_next_key:
                                logger.info("Gemini key #%d rate-limited; auto-rotating to key #%d", key_idx + 1, key_idx + 2)
                                rotate_to_next_key = True
                                break
                            if switch_on_quota or quota_failures >= 2:
                                raise
                            break
                        if switch_on_quota and cause in ("http_402","http_403","http_401","connection","timeout"):
                            raise RuntimeError(f"Gemini unavailable ({cause})") from None
                        # All models and keys share the same transport. A connection
                        # outage is not a reason to exhaust the whole model pool.
                        if cause == "connection":
                            if attempt == 1 and max_retries > 1:
                                time.sleep(1)
                                continue
                            raise RuntimeError("Gemini unavailable (connection)") from None
                        if cause in ("http_401", "http_403"):
                            if has_next_key:
                                logger.info("Gemini key #%d rejected (%s); auto-rotating to key #%d", key_idx + 1, cause, key_idx + 2)
                                rotate_to_next_key = True
                                break
                            raise RuntimeError("Gemini access denied. Check the configured credential.") from None
                        if cause == "http_404":
                            break
                        if cause.startswith("http_4") and cause != "http_408":
                            raise RuntimeError(f"Gemini request rejected ({cause}).") from None
                        transient_failures += 1
                        if transient_failures >= 3:
                            if has_next_key:
                                rotate_to_next_key = True
                                break
                            raise RuntimeError(f"Gemini structured generation failed ({cause}).") from None
                        if gemini_limits.transient(exc):
                            break
                        if attempt < max_retries:
                            time.sleep(2**attempt)

        if isinstance(last_err, gemini_limits.RateLimited):
            raise last_err
        raise RuntimeError(f"Gemini structured generation failed ({gemini_limits.category(last_err)}).") from None
