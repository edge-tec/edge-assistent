"""Gemini API script generation module supporting Short Form and Long Form formats."""

from __future__ import annotations

import logging
import time

from google import genai
from modules.meter import measured
from modules import api_quota, gemini_limits
from google.genai import types

from src.models import VideoFormat, VideoScript

logger = logging.getLogger(__name__)

SHORT_FORM_GUIDANCE = """
Format: Short Form vertical video (45-60 seconds total, 4 to 6 scenes).
Required structure in exact order:
1. Hook (1 scene): Pattern-interrupt opening line that grabs attention in the first 3 seconds.
2. Context (1-2 scenes): Quick framing of why this matters or the core tension.
3. Solution (1-2 scenes): Actionable insight, takeaway, or demonstration.
4. CTA (1 scene): Concise, punchy call to action.
Keep each scene's narration crisp (15-28 words) so pacing stays energetic.
""".strip()

LONG_FORM_GUIDANCE = """
Format: Long Form horizontal video (3-5 minutes total, 8 to 12 scenes across 6 chapters).
Required multi-chapter structure in exact order:
1. Intro (1-2 scenes): Compelling hook and roadmap of what the viewer will learn.
2. Problem (1-2 scenes): Clear breakdown of the pain point, misconception, or challenge.
3. Deep Dive (2-3 scenes): Core concepts, mechanisms, or real-world examples.
4. Practical Steps (2-3 scenes): Step-by-step actionable implementation.
5. Tips (1-2 scenes): Pro tips, pitfalls to avoid, and optimization advice.
6. Outro (1 scene): Crisp recap and strong call to action.
Keep each scene's narration focused (35-65 words) for natural visual cuts.
""".strip()


STYLE_PROMPTS: dict[str, str] = {
    "Documentary": "Authoritative, investigative, cinematic documentary tone with vivid imagery and dramatic pacing.",
    "Storytelling / Horror": "Immersive, atmospheric storytelling with suspense, mystery, emotional tension, and eerie imagery.",
    "Tech Explainer": "Crisp, clear, modern tech explainer tone with concrete examples and actionable takeaways.",
    "Motivational": "High-energy, punchy, inspiring tone with short rhythmic sentences and bold hooks.",
    "News / Current Affairs": "Sharp, objective, fast-paced newsroom delivery highlighting key facts and real-world impact.",
}


class ScriptGenerator:
    """Generates structured, scene-segmented video scripts using Gemini."""

    FALLBACK_MODELS: tuple[str, ...] = (
        "gemini-3.5-flash-lite",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
    )

    def __init__(self, api_key: str, model: str = "gemini-3.5-flash-lite") -> None:
        self._quota_key = api_key
        self._client = genai.Client(api_key=api_key, http_options={"retry_options": {"attempts": 1}, "timeout": 35_000})
        self._model = model

    def _candidate_models(self) -> list[str]:
        models = [self._model]
        for fallback in self.FALLBACK_MODELS:
            if fallback not in models:
                models.append(fallback)
        return models

    def generate(
        self,
        topic: str,
        video_format: VideoFormat,
        language: str = "Bangla",
        content_style: str = "Documentary",
        memory_context: str = "",
        max_retries: int = 2,
    ) -> VideoScript:
        """Generate a structured VideoScript + YouTube SEO pack for the given topic."""
        topic_clean = topic.strip()
        if not topic_clean:
            raise ValueError("Topic must be a non-empty string.")

        format_guidance = (
            SHORT_FORM_GUIDANCE if video_format == VideoFormat.SHORT else LONG_FORM_GUIDANCE
        )
        style_guidance = STYLE_PROMPTS.get(content_style, STYLE_PROMPTS["Documentary"])
        learned_block = f"\n{memory_context.strip()}\n" if memory_context.strip() else ""

        prompt = (
            f"You are an expert video scriptwriter, visual director, and YouTube SEO strategist.\n"
            f"Write an engaging, natural-sounding voiceover script in {language} about:\n"
            f"Topic: {topic_clean}\n"
            f"Style & Tone ({content_style}): {style_guidance}\n"
            f"{learned_block}\n"
            f"{format_guidance}\n\n"
            f"Rules:\n"
            f"- Write title, description, and every scene's narration in natural, conversational {language}.\n"
            f"- Set video_format to '{video_format.value}'.\n"
            f"- Number scenes sequentially starting at 1.\n"
            f"- Write narration strictly as spoken text (no brackets, no stage directions, no emojis).\n"
            f"- IMPORTANT: Keep visual_query (2-4 words) and fallback_query (1-2 words) strictly in ENGLISH "
            f"so Pixabay/Pexels stock video search returns accurate footage.\n"
            f"- Populate the seo object completely: 3 viral_titles in {language}, a YouTube description in {language}, "
            f"5-8 hashtags, 10-15 tags, and a detailed English thumbnail_prompt for a high-CTR thumbnail.\n"
        )

        last_err: Exception | None = None
        for index,model_name in enumerate(self._candidate_models()):
            for attempt in range(1, max_retries + 1):
                try:
                    logger.info(
                        "Generating %s script with %s (attempt %d/%d)...",
                        video_format.value,
                        model_name,
                        attempt,
                        max_retries,
                    )
                    response = measured(self._client.models.generate_content, _key=self._quota_key,
                        _route="retry" if attempt>1 else "fallback" if index else "",
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_json_schema=VideoScript.model_json_schema(),
                            temperature=0.7,
                        ),
                    )
                    if not response.text:
                        raise RuntimeError("Gemini returned an empty response.")

                    script = VideoScript.model_validate_json(response.text)
                    script.video_format = video_format
                    logger.info(
                        "Generated script '%s' with %d scenes using %s.",
                        script.title,
                        len(script.scenes),
                        model_name,
                    )
                    return script
                except (api_quota.BudgetExceeded,api_quota.BudgetUnavailable):
                    raise
                except Exception as exc:
                    last_err = exc
                    cause = gemini_limits.category(exc)
                    logger.warning(
                        "Script generation failed with %s (attempt %d/%d): %s",
                        model_name,
                        attempt,
                        max_retries,
                        cause,
                    )
                    # If model is unavailable/404, skip retries and move immediately to next fallback model.
                    if cause.startswith("http_4") and cause not in ("http_404","http_408"):
                        raise RuntimeError(f"Script generation rejected ({cause})") from None
                    if cause in ("http_404","quota_429") or gemini_limits.transient(exc):
                        break
                    if attempt < max_retries:
                        time.sleep(2**attempt)

        raise RuntimeError(f"Script generation failed across all models: {gemini_limits.category(last_err)}")
