"""Shared Google Gemini structured JSON helper with retries and 404 model fallback."""

from __future__ import annotations

import logging
import time
from typing import TypeVar

from google import genai
from modules.meter import measured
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


class GeminiBrain:
    """Resilient wrapper around google-genai for structured JSON generation."""

    def __init__(self, api_key: str, model: str = "gemini-3.5-flash-lite", timeout_ms: int = 35_000) -> None:
        if not api_key.strip():
            raise ValueError("GEMINI_API_KEY is required.")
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
        models = [self._model] + [m for m in FALLBACK_MODELS if m != self._model]
        last_err: Exception | None = None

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
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(**config_kwargs),
                    )
                    if not response.text:
                        raise RuntimeError(f"Empty response from Gemini model {model_name}.")
                    return schema.model_validate_json(response.text)
                except Exception as exc:
                    last_err = exc
                    err_str = str(exc)
                    logger.warning(
                        "Gemini call failed on %s (attempt %d/%d): %s",
                        model_name,
                        attempt,
                        max_retries,
                        exc,
                    )
                    if any(code in err_str for code in ("404", "NOT_FOUND", "429", "RESOURCE_EXHAUSTED", "Too Many Requests")):
                        break
                    if attempt < max_retries:
                        time.sleep(2**attempt)

        raise RuntimeError(f"Gemini structured generation failed: {last_err}")
