"""Single-call Gemini AI Responder & Viewer Suggestion Miner (Bengali, Banglish, English)."""

from __future__ import annotations

import logging
import os

from pydantic import BaseModel, Field

from modules.gemini_client import GeminiBrain

logger = logging.getLogger(__name__)


class AIResponseResult(BaseModel):
    """Structured JSON output from Gemini for every incoming comment or DM."""

    should_reply: bool = Field(
        ...,
        description="False for spam, promo links, bots, gibberish, or abusive/toxic messages; True otherwise.",
    )
    reply_text: str = Field(
        default="",
        description="Short, warm, human-like reply matching the viewer's exact language (Bengali, Banglish, or English).",
    )
    is_good_suggestion: bool = Field(
        default=False,
        description="True if the viewer suggests a video topic or asks a great video-worthy question.",
    )
    extracted_topic: str = Field(
        default="",
        description="Clean, engaging video topic title written in Bengali if is_good_suggestion is True, else empty string.",
    )
    priority_score: int = Field(
        default=1,
        ge=1,
        le=10,
        description="Viral & audience-demand priority score from 1 (low) to 10 (must-make viral idea).",
    )


class AIResponder:
    """Analyzes comments & DMs in a single Gemini structured JSON call."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        niche: str | None = None,
        brain: GeminiBrain | None = None,
    ) -> None:
        self._niche = niche or os.getenv("CHANNEL_NICHE", "Bangla Tech, AI & Documentary")
        if brain is not None:
            self._brain = brain
        else:
            key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
            mdl = (model or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")).strip()
            self._brain = GeminiBrain(api_key=key, model=mdl)

    def analyze(
        self,
        user_text: str,
        platform: str = "facebook",
        interaction_type: str = "comment",
        author: str = "Viewer",
    ) -> AIResponseResult:
        """Analyze one comment or DM and return reply + spam filter + Bengali suggestion extraction."""
        cleaned = user_text.strip()
        if not cleaned:
            return AIResponseResult(
                should_reply=False,
                reply_text="",
                is_good_suggestion=False,
                extracted_topic="",
                priority_score=1,
            )

        system_prompt = (
            f"You are the friendly human community manager for a '{self._niche}' creator on YouTube and Facebook.\n"
            "Rules:\n"
            "1. Set should_reply=false for spam, scam links, crypto/forex promos, bot comments, or abusive hate speech.\n"
            "2. Otherwise set should_reply=true and write a short (1-2 sentences), warm, natural reply_text "
            "matching the viewer's EXACT language style:\n"
            "   - If viewer writes Bengali script -> reply in natural Bengali.\n"
            "   - If viewer writes Banglish (Bengali in Latin letters) -> reply in friendly Banglish or natural Bengali.\n"
            "   - If viewer writes English -> reply in natural English.\n"
            "3. Set is_good_suggestion=true if the viewer requests a video topic or asks a strong video-worthy question.\n"
            "4. Whenever is_good_suggestion=true, write extracted_topic as a clean, catchy Bengali video title "
            "and score priority_score from 1 to 10 (6+ means worth producing).\n"
            "5. If is_good_suggestion=false, set extracted_topic='' and priority_score=1."
        )

        prompt = (
            f"Platform: {platform} ({interaction_type})\n"
            f"Author: {author}\n"
            f"Message: {cleaned}\n"
        )

        result = self._brain.generate_structured(
            prompt=prompt,
            schema=AIResponseResult,
            system_instruction=system_prompt,
            temperature=0.5,
        )
        if not result.is_good_suggestion:
            result.extracted_topic = ""
        return result
