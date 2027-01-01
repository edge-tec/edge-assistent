"""Shared Google Gemini structured JSON helper with retries and 404 model fallback."""

from __future__ import annotations

import logging
import time
from typing import TypeVar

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
    """Resilient wrapper around google-genai for structured JSON generation."""

    def __init__(self, api_key: str, model: str = "gemini-3.5-flash-lite", timeout_ms: int = 35_000, *, db_path=None) -> None:
        if not api_key.strip():
            raise ValueError("GEMINI_API_KEY is required.")
        self._db_path=db_path
        self._quota_key = api_key
        self._client = genai.Client(api_key=api_key.strip(), http_options={"retry_options": {"attempts": 1}, "timeout": timeout_ms})
        self._model = model.strip() or "gemini-3.5-flash-lite"

    def generate_structured(
        self,
        prompt: str | list[str | types.Part],
        schema: type[T],
        system_instruction: str | None = None,
        temperature: float = 0.7,
        max_retries: int = 2,
    ) -> T:
        """Call Gemini with Pydantic JSON schema enforcement, automatic retries, and 404 fallback."""
        models = model_chain(self._model)
        last_err: Exception | None = None

        quota_failures = 0
        transient_failures = 0
        for model_name in models:
            for attempt in range(1, max_retries + 1):
                try:
                    config_kwargs: dict = {
                        "response_mime_type": "application/json",
                        "response_json_schema": schema.model_json_schema(),
                        "temperature": temperature,
                    }
                    if system_instruction:
                        config_kwargs["system_instruction"] = system_instruction

                    response = measured(self._client.models.generate_content, _key=self._quota_key,
                        _db_path=self._db_path,
                        _route="retry" if attempt>1 else "fallback" if model_name!=models[0] else "",
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(**config_kwargs),
                    )
                    if not response.text:
                        raise RuntimeError(f"Empty response from Gemini model {model_name}.")
                    return schema.model_validate_json(response.text)
                except (api_quota.BudgetExceeded,api_quota.BudgetUnavailable):
                    raise
                except Exception as exc:
                    last_err = exc
                    cause = gemini_limits.category(exc)
                    logger.warning(
                        "Gemini call failed on %s (attempt %d/%d): %s",
                        model_name,
                        attempt,
                        max_retries,
                        gemini_limits.category(exc),
                    )
                    if isinstance(exc, gemini_limits.RateLimited):
                        quota_failures += 1
                        if quota_failures >= 2:
                            raise
                        break
                    if gemini_limits.category(exc) in ("http_401","http_403"):
                        raise RuntimeError("Gemini access denied. Check the configured credential.") from None
                    if cause=="http_404":
                        break
                    if cause.startswith("http_4") and cause!="http_408":
                        raise RuntimeError(f"Gemini request rejected ({cause}).") from None
                    transient_failures += 1
                    if transient_failures>=3:
                        raise RuntimeError(f"Gemini structured generation failed ({cause}).") from None
                    if gemini_limits.transient(exc):
                        break
                    if attempt < max_retries:
                        time.sleep(2**attempt)

        raise RuntimeError(f"Gemini structured generation failed ({gemini_limits.category(last_err)}).") from None
