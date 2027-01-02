"""Advanced Multi-Provider Human-Like AI Voice Engine, Script-to-Speech Optimizer, AI Voice Director & Automated Voice QA.

Permanently resolves robotic narration by:
1. Auditing active voice providers and blocking low-quality robotic system voices.
2. Transforming written scripts into natural spoken-language scripts (preserving original facts,
   normalizing bn-BD Bangladeshi Bengali numbers/dates/currencies/acronyms & code-switching,
   and applying a persistent pronunciation dictionary).
3. Directing scene-by-scene emotion, pacing, energy, pauses, and emphasis via AIVoiceDirector.
4. Synthesizing via authorized Premium (ElevenLabs, OpenAI gpt-4o-mini-tts, Google Gemini TTS,
   Google Cloud Neural TTS, Microsoft Azure Neural TTS, Cartesia) and verified Free/Local Neural
   (Edge Neural TTS, Kokoro, Piper, Coqui XTTS) engines with quality-gated failover.
5. Running real measurable audio quality checks via FFprobe/FFmpeg (clipping, silence ratio,
   loudness, RMS dynamic range, duration sanity, Whisper script-alignment) and mastering to
   48 kHz WAV / -14 LUFS / -1 dBTP without over-processing.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import json
import logging
import math
import os
import re
import shutil
import subprocess
import time
import unicodedata
import wave
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import requests

from config.settings import Settings

logger = logging.getLogger("modules.voice_engine")


class VoiceStageBlockedError(RuntimeError):
    """Raised when no authorized provider meets minimum human-like voice quality requirements."""

    def __init__(self, reason: str, report: dict[str, Any] | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.report = report or {}


# ---------------------------------------------------------------------------
# Provider Capabilities & Verified Metadata Catalog
# ---------------------------------------------------------------------------

VOICE_PROVIDER_CATALOG: dict[str, dict[str, Any]] = {
    "elevenlabs": {
        "name": "ElevenLabs Multilingual v2",
        "tier": "premium",
        "commercial_ok": True,
        "supports_emotion": True,
        "supports_ssml": False,
        "supported_locales": ["bn-BD", "bn-IN", "en-US", "en-GB", "en-AU", "en-INTL"],
        "bn_quality": 95,
        "en_quality": 99,
        "cost_per_1k_chars_usd": 0.18,
        "license": "Commercial API Terms",
    },
    "openai_tts": {
        "name": "OpenAI GPT-4o Mini TTS",
        "tier": "premium",
        "commercial_ok": True,
        "supports_emotion": True,
        "supports_ssml": False,
        "supported_locales": ["bn-BD", "bn-IN", "en-US", "en-GB", "en-AU", "en-INTL"],
        "bn_quality": 91,
        "en_quality": 98,
        "cost_per_1k_chars_usd": 0.015,
        "license": "OpenAI Commercial API Terms",
    },
    "azure_tts": {
        "name": "Microsoft Azure Neural TTS",
        "tier": "premium",
        "commercial_ok": True,
        "supports_emotion": True,
        "supports_ssml": True,
        "supported_locales": ["bn-BD", "bn-IN", "en-US", "en-GB", "en-AU", "en-INTL"],
        "bn_quality": 96,
        "en_quality": 96,
        "cost_per_1k_chars_usd": 0.016,
        "license": "Azure Cognitive Services Commercial Terms",
    },
    "gemini_tts": {
        "name": "Google Gemini Studio TTS",
        "tier": "premium",
        "commercial_ok": True,
        "supports_emotion": True,
        "supports_ssml": False,
        "supported_locales": ["bn-BD", "bn-IN", "en-US", "en-GB", "en-AU", "en-INTL"],
        "bn_quality": 94,
        "en_quality": 96,
        "cost_per_1k_chars_usd": 0.01,
        "license": "Google Gemini API Terms",
    },
    "google_cloud_tts": {
        "name": "Google Cloud Neural2 / Chirp3 TTS",
        "tier": "premium",
        "commercial_ok": True,
        "supports_emotion": False,
        "supports_ssml": True,
        "supported_locales": ["bn-IN", "en-US", "en-GB", "en-AU", "en-INTL"],
        "bn_quality": 90,
        "en_quality": 96,
        "cost_per_1k_chars_usd": 0.016,
        "license": "Google Cloud Commercial Terms",
    },
    "cartesia": {
        "name": "Cartesia Sonic-2 Neural TTS",
        "tier": "premium",
        "commercial_ok": True,
        "supports_emotion": True,
        "supports_ssml": False,
        "supported_locales": ["en-US", "en-GB", "en-AU", "en-INTL"],
        "bn_quality": 60,
        "en_quality": 97,
        "cost_per_1k_chars_usd": 0.035,
        "license": "Cartesia Commercial API Terms",
    },
    "edge_tts": {
        "name": "Microsoft Edge Neural TTS",
        "tier": "free",
        "commercial_ok": True,
        "supports_emotion": False,
        "supports_ssml": False,
        "supported_locales": ["bn-BD", "bn-IN", "en-US", "en-GB", "en-AU", "en-INTL"],
        "bn_quality": 92,
        "en_quality": 91,
        "cost_per_1k_chars_usd": 0.0,
        "license": "Verify intended usage against Microsoft Edge TTS terms",
    },
    "kokoro_local": {
        "name": "Kokoro-82M Local Neural TTS",
        "tier": "local",
        "commercial_ok": True,
        "supports_emotion": False,
        "supports_ssml": False,
        "supported_locales": ["en-US", "en-GB", "en-AU", "en-INTL"],
        "bn_quality": 40,
        "en_quality": 93,
        "cost_per_1k_chars_usd": 0.0,
        "license": "Apache-2.0",
    },
    "coqui_xtts": {
        "name": "Coqui XTTS-v2 Local Server",
        "tier": "local",
        "commercial_ok": False,
        "supports_emotion": True,
        "supports_ssml": False,
        "supported_locales": ["en-US", "en-GB", "en-AU", "en-INTL"],
        "bn_quality": 55,
        "en_quality": 90,
        "cost_per_1k_chars_usd": 0.0,
        "license": "CPML (Non-Commercial unless licensed)",
    },
    "piper_local": {
        "name": "Piper Local Neural ONNX TTS",
        "tier": "local",
        "commercial_ok": True,
        "supports_emotion": False,
        "supports_ssml": False,
        "supported_locales": ["en-US", "en-GB", "en-AU", "en-INTL"],
        "bn_quality": 50,
        "en_quality": 86,
        "cost_per_1k_chars_usd": 0.0,
        "license": "MIT",
    },
}

DEFAULT_VOICES_BY_LOCALE: dict[str, dict[str, str]] = {
    "bn-BD": {
        "edge_tts": "bn-BD-NabanitaNeural",
        "edge_tts_male": "bn-BD-PradeepNeural",
        "azure_tts": "bn-BD-NabanitaNeural",
        "azure_tts_male": "bn-BD-PradeepNeural",
        "gemini_tts": "Kore",
        "openai_tts": "onyx",
        "elevenlabs": "pNInz6obpgDQGcFmaJgB",
        "google_cloud_tts": "bn-IN-Wavenet-A",
    },
    "bn-IN": {
        "edge_tts": "bn-IN-TanishaaNeural",
        "edge_tts_male": "bn-IN-BashkarNeural",
        "azure_tts": "bn-IN-TanishaaNeural",
        "azure_tts_male": "bn-IN-BashkarNeural",
        "gemini_tts": "Kore",
        "openai_tts": "nova",
        "elevenlabs": "pNInz6obpgDQGcFmaJgB",
        "google_cloud_tts": "bn-IN-Wavenet-A",
    },
    "en-US": {
        "edge_tts": "en-US-AndrewNeural",
        "edge_tts_female": "en-US-AvaNeural",
        "azure_tts": "en-US-AndrewMultilingualNeural",
        "gemini_tts": "Charon",
        "openai_tts": "onyx",
        "elevenlabs": "pNInz6obpgDQGcFmaJgB",
        "google_cloud_tts": "en-US-Neural2-D",
        "cartesia": "a0e99841-438c-4a64-b679-ae501e7d6091",
        "kokoro_local": "am_adam",
    },
    "en-GB": {
        "edge_tts": "en-GB-RyanNeural",
        "edge_tts_female": "en-GB-SoniaNeural",
        "azure_tts": "en-GB-RyanNeural",
        "gemini_tts": "Fenrir",
        "openai_tts": "fable",
        "elevenlabs": "onwK4e9ZLuTAKqWW03F9",
        "google_cloud_tts": "en-GB-Neural2-B",
        "kokoro_local": "bm_george",
    },
    "en-AU": {
        "edge_tts": "en-AU-WilliamNeural",
        "edge_tts_female": "en-AU-NatashaNeural",
        "azure_tts": "en-AU-WilliamNeural",
        "gemini_tts": "Puck",
        "openai_tts": "echo",
        "elevenlabs": "IKne3meq5aSn9XLyUdCD",
        "google_cloud_tts": "en-AU-Neural2-B",
    },
    "en-INTL": {
        "edge_tts": "en-US-BrianMultilingualNeural",
        "azure_tts": "en-US-BrianMultilingualNeural",
        "gemini_tts": "Kore",
        "openai_tts": "alloy",
        "elevenlabs": "21m00Tcm4TlvDq8ikWAM",
        "google_cloud_tts": "en-US-Neural2-J",
    },
}

NARRATION_STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "documentary": {
        "emotion": "cinematic_authoritative",
        "speed": 0.96,
        "pitch_hz": "-2Hz",
        "energy": "measured",
        "pause_after_ms": 420,
        "azure_style": "narration-professional",
        "instruction": "Speak as a warm, authoritative human documentary narrator with natural breathing, subtle pauses, and clear storytelling cadence.",
    },
    "storytelling": {
        "emotion": "engaging_narrative",
        "speed": 0.98,
        "pitch_hz": "+0Hz",
        "energy": "expressive",
        "pause_after_ms": 380,
        "azure_style": "narration-relaxed",
        "instruction": "Deliver with natural human storytelling warmth, subtle emotional inflection, and smooth sentence transitions.",
    },
    "educational": {
        "emotion": "clear_articulate",
        "speed": 0.97,
        "pitch_hz": "+0Hz",
        "energy": "balanced",
        "pause_after_ms": 340,
        "azure_style": "friendly",
        "instruction": "Speak clearly, warmly, and articulately like an expert teacher explaining concepts naturally.",
    },
    "news": {
        "emotion": "crisp_broadcast",
        "speed": 1.02,
        "pitch_hz": "+0Hz",
        "energy": "confident",
        "pause_after_ms": 280,
        "azure_style": "newscast-formal",
        "instruction": "Deliver with crisp, confident broadcast-journalist clarity and steady natural rhythm.",
    },
    "conversational": {
        "emotion": "warm_friendly",
        "speed": 1.0,
        "pitch_hz": "+1Hz",
        "energy": "natural",
        "pause_after_ms": 260,
        "azure_style": "chat",
        "instruction": "Speak naturally like a knowledgeable friend having a genuine conversation.",
    },
    "motivational": {
        "emotion": "inspiring_resonant",
        "speed": 1.01,
        "pitch_hz": "+2Hz",
        "energy": "high",
        "pause_after_ms": 350,
        "azure_style": "hopeful",
        "instruction": "Deliver with heartfelt human conviction, uplifting rhythm, and powerful emphasis on key ideas.",
    },
    "emotional": {
        "emotion": "empathetic_intimate",
        "speed": 0.92,
        "pitch_hz": "-2Hz",
        "energy": "soft",
        "pause_after_ms": 500,
        "azure_style": "empathetic",
        "instruction": "Speak softly and sincerely with authentic emotional nuance and unhurried pauses.",
    },
    "historical": {
        "emotion": "gravitas_documentary",
        "speed": 0.94,
        "pitch_hz": "-3Hz",
        "energy": "deep",
        "pause_after_ms": 460,
        "azure_style": "documentary-narration",
        "instruction": "Narrate with deep historical gravitas, deliberate pacing, and cinematic documentary presence.",
    },
    "mystery": {
        "emotion": "suspenseful_intimate",
        "speed": 0.93,
        "pitch_hz": "-3Hz",
        "energy": "tense",
        "pause_after_ms": 480,
        "azure_style": "whispering",
        "instruction": "Narrate with controlled mystery and suspense, leaning into dramatic pauses without sounding theatrical or artificial.",
    },
    "tech_explainer": {
        "emotion": "sharp_curious",
        "speed": 1.02,
        "pitch_hz": "+0Hz",
        "energy": "focused",
        "pause_after_ms": 280,
        "azure_style": "narration-professional",
        "instruction": "Speak like a modern tech explainer: sharp, curious, lucid, and effortlessly conversational.",
    },
    "luxury": {
        "emotion": "refined_poised",
        "speed": 0.93,
        "pitch_hz": "-2Hz",
        "energy": "calm",
        "pause_after_ms": 450,
        "azure_style": "calm",
        "instruction": "Speak with refined, unhurried elegance and calm, resonant poise.",
    },
    "shorts": {
        "emotion": "energetic_hook",
        "speed": 1.08,
        "pitch_hz": "+2Hz",
        "energy": "high",
        "pause_after_ms": 180,
        "azure_style": "excited",
        "instruction": "Deliver punchy, engaging short-form narration with crisp articulation and vibrant energy—never rushed or slurred.",
    },
}

VOICE_MODES: dict[str, list[str]] = {
    "maximum_quality": ["elevenlabs", "azure_tts", "openai_tts", "gemini_tts", "google_cloud_tts", "cartesia", "edge_tts"],
    "balanced_quality": ["azure_tts", "openai_tts", "gemini_tts", "elevenlabs", "edge_tts", "google_cloud_tts", "kokoro_local"],
    "free_voice": ["edge_tts", "gemini_tts", "kokoro_local", "piper_local"],
    "local_offline": ["kokoro_local", "piper_local", "coqui_xtts"],
    "auto_smart": ["elevenlabs", "azure_tts", "openai_tts", "gemini_tts", "edge_tts", "google_cloud_tts", "cartesia", "kokoro_local", "piper_local"],
}


# ---------------------------------------------------------------------------
# Pronunciation Dictionary (Persistent bn-BD + English)
# ---------------------------------------------------------------------------

DEFAULT_PRONUNCIATION_DICT: dict[str, dict[str, str]] = {
    "bn-BD": {
        "AI": "এ আই",
        "YouTube": "ইউটিউব",
        "API": "এ পি আই",
        "SEO": "এস ই ও",
        "GDP": "জি ডি পি",
        "NASA": "নাসা",
        "WHO": "হু",
        "UN": "জাতিসংঘ",
        "USA": "যুক্তরাষ্ট্র",
        "UK": "যুক্তরাজ্য",
        "BDT": "টাকা",
        "USD": "মার্কিন ডলার",
        "FFmpeg": "এফ এফ এম পেগ",
        "HyperFrames": "হাইপার ফ্রেমস",
        "ToLet24": "টুলেট টোয়েন্টি ফোর",
        "ChatGPT": "চ্যাট জিপিটি",
        "Google": "গুগল",
        "Bangladesh": "বাংলাদেশ",
        "Dhaka": "ঢাকা",
    },
    "en": {
        "FFmpeg": "F F mpeg",
        "HyperFrames": "Hyper Frames",
        "ToLet24": "To Let Twenty Four",
        "UI": "U I",
        "API": "A P I",
        "SEO": "S E O",
        "SQL": "sequel",
        "AI": "A I",
        "LUFS": "luffs",
        "dBTP": "decibels true peak",
    },
}


class PronunciationDictionary:
    """Persistent pronunciation dictionary supporting bn-BD, bn-IN, and English overrides."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or Path("storage/pronunciation_dictionary.json")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data = self._load()

    def _load(self) -> dict[str, dict[str, str]]:
        merged = {k: dict(v) for k, v in DEFAULT_PRONUNCIATION_DICT.items()}
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for lang, entries in raw.items():
                        if isinstance(entries, dict):
                            merged.setdefault(lang, {}).update({str(k): str(v) for k, v in entries.items()})
            except (OSError, ValueError):
                pass
        else:
            self._save(merged)
        return merged

    def _save(self, data: dict[str, dict[str, str]]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def get_all(self, locale: str | None = None) -> dict[str, Any]:
        if locale:
            key = "bn-BD" if locale.lower().startswith("bn") else "en"
            return dict(self._data.get(key, {}))
        return {k: dict(v) for k, v in self._data.items()}

    def set_entry(self, term: str, spoken: str, locale: str = "bn-BD") -> dict[str, str]:
        key = "bn-BD" if locale.lower().startswith("bn") else "en"
        clean_term = term.strip()
        clean_spoken = spoken.strip()
        if not clean_term or not clean_spoken:
            raise ValueError("Both term and spoken pronunciation must be non-empty.")
        self._data.setdefault(key, {})[clean_term] = clean_spoken
        self._save(self._data)
        return dict(self._data[key])

    def delete_entry(self, term: str, locale: str = "bn-BD") -> bool:
        key = "bn-BD" if locale.lower().startswith("bn") else "en"
        bucket = self._data.get(key, {})
        if term in bucket:
            del bucket[term]
            self._save(self._data)
            return True
        return False

    def apply(self, text: str, locale: str = "bn-BD") -> str:
        key = "bn-BD" if locale.lower().startswith("bn") else "en"
        entries = self._data.get(key, {})
        out = text
        # Longest keys first to avoid partial shadowing
        for term in sorted(entries.keys(), key=len, reverse=True):
            spoken = entries[term]
            if re.match(r"^[A-Za-z0-9_]+$", term):
                out = re.sub(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", spoken, out)
            else:
                out = out.replace(term, spoken)
        return out


# ---------------------------------------------------------------------------
# Bengali & English Number / Currency / Date Speech Normalization
# ---------------------------------------------------------------------------

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

_BN_0_TO_99 = [
    "শূন্য", "এক", "দুই", "তিন", "চার", "পাঁচ", "ছয়", "সাত", "আট", "নয়",
    "দশ", "এগারো", "বারো", "তেরো", "চৌদ্দ", "পনেরো", "ষোলো", "সতেরো", "আঠারো", "উনিশ",
    "বিশ", "একুশ", "বাইশ", "তেইশ", "চব্বিশ", "পঁচিশ", "ছাব্বিশ", "সাতাশ", "আটাশ", "ঊনত্রিশ",
    "ত্রিশ", "একত্রিশ", "বত্রিশ", "তেত্রিশ", "চৌত্রিশ", "পঁয়ত্রিশ", "ছত্রিশ", "সাঁইত্রিশ", "আটত্রিশ", "ঊনচল্লিশ",
    "চল্লিশ", "একচল্লিশ", "বিয়াল্লিশ", "তেতাল্লিশ", "চুয়াল্লিশ", "পঁয়তাল্লিশ", "ছেচল্লিশ", "সাতচল্লিশ", "আটচল্লিশ", "ঊনপঞ্চাশ",
    "পঞ্চাশ", "একান্ন", "বায়ান্ন", "তিপ্পান্ন", "চুয়ান্ন", "পঞ্চান্ন", "ছাপ্পান্ন", "সাতান্ন", "আটান্ন", "ঊনষাট",
    "ষাট", "একষট্টি", "বাষট্টি", "তেষট্টি", "চৌষট্টি", "পঁয়ষট্টি", "ছেষট্টি", "সাতষট্টি", "আটষট্টি", "ঊনসত্তর",
    "সত্তর", "একাত্তর", "বাহাত্তর", "তিয়াত্তর", "চুয়াত্তর", "পঁচাত্তর", "ছিয়াত্তর", "সাতাত্তর", "আটাত্তর", "ঊনআশি",
    "আশি", "একাশি", "বিরাশি", "তিরাশি", "চুরাশি", "পঁচাশি", "ছিয়াশি", "সাতাশি", "আটাশি", "ঊননব্বই",
    "নব্বই", "একানব্বই", "বিরানব্বই", "তিরানব্বই", "চুরানব্বই", "পঁচানব্বই", "ছিয়ানব্বই", "সাতানব্বই", "আটানব্বই", "নিরানব্বই",
]


def int_to_bangla_words(n: int) -> str:
    """Convert an integer into natural Bangladeshi Bengali spoken words (hajar, lakh, koti)."""
    if n < 0:
        return "মাইনাস " + int_to_bangla_words(-n)
    if n < 100:
        return _BN_0_TO_99[n]
    parts: list[str] = []
    if n >= 10_000_000:
        koti, n = divmod(n, 10_000_000)
        parts.append(f"{int_to_bangla_words(koti)} কোটি")
    if n >= 100_000:
        lakh, n = divmod(n, 100_000)
        parts.append(f"{int_to_bangla_words(lakh)} লক্ষ")
    if n >= 1_000:
        hajar, n = divmod(n, 1_000)
        parts.append(f"{int_to_bangla_words(hajar)} হাজার")
    if n >= 100:
        shoto, n = divmod(n, 100)
        parts.append(f"{_BN_0_TO_99[shoto]} শত")
    if n > 0:
        parts.append(_BN_0_TO_99[n])
    return " ".join(parts)


_EN_ONES = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
]
_EN_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def int_to_english_words(n: int) -> str:
    if n < 0:
        return "minus " + int_to_english_words(-n)
    if n < 20:
        return _EN_ONES[n]
    if n < 100:
        t, r = divmod(n, 10)
        return _EN_TENS[t] + (f" {_EN_ONES[r]}" if r else "")
    if n < 1000:
        h, r = divmod(n, 100)
        return f"{_EN_ONES[h]} hundred" + (f" {int_to_english_words(r)}" if r else "")
    if n < 1_000_000:
        k, r = divmod(n, 1000)
        return f"{int_to_english_words(k)} thousand" + (f" {int_to_english_words(r)}" if r else "")
    if n < 1_000_000_000:
        m, r = divmod(n, 1_000_000)
        return f"{int_to_english_words(m)} million" + (f" {int_to_english_words(r)}" if r else "")
    b, r = divmod(n, 1_000_000_000)
    return f"{int_to_english_words(b)} billion" + (f" {int_to_english_words(r)}" if r else "")


def detect_script_locale(text: str, preferred_locale: str = "") -> str:
    """Detect bn-BD vs en-US reliably from text characters unless explicitly specified."""
    pref = (preferred_locale or "").strip()
    if pref in ("bn-BD", "bn-IN", "en-US", "en-GB", "en-AU", "en-INTL"):
        return pref
    if pref.lower() in ("bangla", "bengali", "bn", "বাংলা"):
        return "bn-BD"
    if pref.lower() in ("english", "en"):
        return "en-US"
    bn_chars = len(re.findall(r"[\u0980-\u09ff]", text or ""))
    en_chars = len(re.findall(r"[A-Za-z]", text or ""))
    if bn_chars >= max(3, en_chars // 2):
        return "bn-BD"
    return "en-US"


class ScriptSpeechOptimizer:
    """Converts written scripts into natural spoken-language scripts while preserving facts."""

    def __init__(self, dictionary: PronunciationDictionary | None = None) -> None:
        self.dictionary = dictionary or PronunciationDictionary()

    def optimize(self, text: str, locale: str = "bn-BD") -> dict[str, Any]:
        """Return both original_script and voice_optimized_script plus applied normalizations."""
        original = unicodedata.normalize("NFC", (text or "").strip())
        if not original:
            return {"original": "", "spoken": "", "locale": locale, "normalizations": []}

        spoken = original
        notes: list[str] = []

        # Strip markdown clutter that makes TTS read symbols mechanically
        cleaned = re.sub(r"[*_`#~]+", "", spoken)
        cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
        cleaned = re.sub(r"\s*[-•▪]\s+", ", ", cleaned)
        if cleaned != spoken:
            notes.append("stripped_markdown_symbols")
            spoken = cleaned

        is_bn = locale.lower().startswith("bn")

        # Currency expansion before general number normalization
        if is_bn:
            def _bn_taka(m: re.Match[str]) -> str:
                num = int(m.group(1).translate(_BN_DIGITS).replace(",", ""))
                suffix = (m.group(2) or "").strip()
                if suffix:
                    return f"{int_to_bangla_words(num)} {suffix}"
                return f"{int_to_bangla_words(num)} টাকা"

            def _bn_usd(m: re.Match[str]) -> str:
                num = int(m.group(1).translate(_BN_DIGITS).replace(",", ""))
                return f"{int_to_bangla_words(num)} মার্কিন ডলার"

            new_spoken = re.sub(r"৳\s*([0-9০-৯][0-9০-৯,]*)(\s*(?:কোটি|লক্ষ|হাজার|শত)\s*টাকা)?", _bn_taka, spoken)
            new_spoken = re.sub(r"\$\s*([0-9০-৯][0-9০-৯,]*)", _bn_usd, new_spoken)
            if new_spoken != spoken:
                notes.append("expanded_bn_currency")
                spoken = new_spoken

            # Percentage expansion
            def _bn_pct(m: re.Match[str]) -> str:
                raw = m.group(1).translate(_BN_DIGITS).replace(",", "")
                if "." in raw:
                    left, right = raw.split(".", 1)
                    d_words = " ".join(_BN_0_TO_99[int(ch)] for ch in right if ch.isdigit())
                    return f"{int_to_bangla_words(int(left))} দশমিক {d_words} শতাংশ"
                return f"{int_to_bangla_words(int(raw))} শতাংশ"

            new_spoken = re.sub(r"([0-9০-৯][0-9০-৯,]*(?:\.[0-9০-৯]+)?)\s*%", _bn_pct, spoken)
            if new_spoken != spoken:
                notes.append("expanded_bn_percent")
                spoken = new_spoken

            # Apply pronunciation dictionary (handles AI, YouTube, ToLet24, NASA, etc.)
            dict_applied = self.dictionary.apply(spoken, locale="bn-BD")
            if dict_applied != spoken:
                notes.append("applied_bn_pronunciation_dict")
                spoken = dict_applied

            # Expand standalone Bengali / Arabic integers into natural spoken Bangla words
            def _bn_num(m: re.Match[str]) -> str:
                raw = m.group(0).translate(_BN_DIGITS).replace(",", "")
                try:
                    if "." in raw:
                        left, right = raw.split(".", 1)
                        d_words = " ".join(_BN_0_TO_99[int(ch)] for ch in right if ch.isdigit())
                        return f"{int_to_bangla_words(int(left))} দশমিক {d_words}"
                    val = int(raw)
                    if val > 999_999_999:
                        return raw
                    return int_to_bangla_words(val)
                except ValueError:
                    return m.group(0)

            new_spoken = re.sub(r"(?<![A-Za-z0-9০-৯])[0-9০-৯][0-9০-৯,]*(?:\.[0-9০-৯]+)?(?![A-Za-z0-9০-৯])", _bn_num, spoken)
            if new_spoken != spoken:
                notes.append("expanded_bn_numbers")
                spoken = new_spoken

            # Natural Bengali punctuation rhythm
            spoken = re.sub(r"\s*;\s*", ", ", spoken)
            spoken = re.sub(r"\s*:\s*", " — ", spoken)
            spoken = re.sub(r"\.{3,}", "… ", spoken)
        else:
            def _en_usd(m: re.Match[str]) -> str:
                num = int(m.group(1).replace(",", ""))
                return f"{int_to_english_words(num)} dollars"

            new_spoken = re.sub(r"\$\s*([0-9][0-9,]*)", _en_usd, spoken)
            new_spoken = re.sub(r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*%", r"\1 percent", new_spoken)
            if new_spoken != spoken:
                notes.append("expanded_en_currency_percent")
                spoken = new_spoken

            dict_applied = self.dictionary.apply(spoken, locale="en")
            if dict_applied != spoken:
                notes.append("applied_en_pronunciation_dict")
                spoken = dict_applied

            spoken = re.sub(r"\s*;\s*", ", ", spoken)
            spoken = re.sub(r"\.{3,}", "... ", spoken)

        spoken = " ".join(spoken.split()).strip()
        return {
            "original": original,
            "spoken": spoken,
            "locale": locale,
            "normalizations": notes,
        }


# ---------------------------------------------------------------------------
# AI Voice Director (Scene-Level Emotional & Pacing Direction)
# ---------------------------------------------------------------------------

@dataclass
class VoiceDirection:
    scene_id: str
    emotion: str
    speaking_speed: float
    pitch_hz: str
    energy_level: str
    pause_before_ms: int
    pause_after_ms: int
    emphasis_words: list[str]
    narrative_tension: float
    azure_style: str
    delivery_instruction: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AIVoiceDirector:
    """Analyzes every scene to produce human-like emotional pacing, emphasis, and rhythm."""

    def direct_scene(
        self,
        scene_id: str,
        narration: str,
        *,
        section: str = "",
        style: str = "documentary",
        scene_index: int = 0,
        total_scenes: int = 1,
        locale: str = "bn-BD",
    ) -> VoiceDirection:
        preset = NARRATION_STYLE_PRESETS.get((style or "documentary").lower(), NARRATION_STYLE_PRESETS["documentary"])
        sec_low = (section or "").lower()
        text_low = (narration or "").lower()

        speed = float(preset["speed"])
        emotion = str(preset["emotion"])
        energy = str(preset["energy"])
        pitch = str(preset["pitch_hz"])
        pause_before = 180 if scene_index > 0 else 80
        pause_after = int(preset["pause_after_ms"])
        tension = 0.5
        azure_style = str(preset["azure_style"])

        # Scene-role dynamic modulation (avoids flat monotonous delivery across entire video)
        if "hook" in sec_low or scene_index == 0:
            speed = min(1.12, speed + 0.04)
            energy = "engaging_high"
            tension = 0.8
            pause_after = max(250, pause_after - 80)
            emotion = f"{emotion}_hook"
        elif "cta" in sec_low or "conclusion" in sec_low or scene_index == max(0, total_scenes - 1):
            speed = max(0.88, speed - 0.03)
            energy = "warm_closing"
            tension = 0.4
            pause_after = min(650, pause_after + 120)
            emotion = "warm_reflective_closing"
        elif "?" in narration or "রহস্য" in narration or "secret" in text_low or "surprising" in text_low or "অবাক" in narration:
            speed = max(0.88, speed - 0.04)
            tension = 0.85
            pause_before = 260
            pause_after = min(600, pause_after + 100)
            emotion = "curious_suspenseful"
        elif "!" in narration or "সতর্ক" in narration or "warning" in text_low or "critical" in text_low:
            speed = min(1.10, speed + 0.02)
            tension = 0.78
            energy = "emphatic"

        # Extract candidate emphasis words (numbers, quoted phrases, long key nouns)
        words = re.findall(r"[\u0980-\u09ff]{5,}|[A-Za-z]{6,}", narration or "")
        emphasis = list(dict.fromkeys(words))[:4]

        locale_note = (
            "Use natural Bangladeshi Bengali (bn-BD) phrasing, clear conjuncts, and authentic intonation."
            if locale.lower().startswith("bn")
            else f"Use natural {locale} articulation with authentic human storytelling intonation."
        )
        instruction = (
            f"{preset['instruction']} {locale_note} "
            f"Scene role: {section or 'body'}. Emotion: {emotion}. Energy: {energy}."
        )
        return VoiceDirection(
            scene_id=scene_id,
            emotion=emotion,
            speaking_speed=round(max(0.82, min(1.18, speed)), 3),
            pitch_hz=pitch,
            energy_level=energy,
            pause_before_ms=pause_before,
            pause_after_ms=pause_after,
            emphasis_words=emphasis,
            narrative_tension=round(tension, 2),
            azure_style=azure_style,
            delivery_instruction=instruction,
        )


# ---------------------------------------------------------------------------
# Measurable Audio Quality Assurance (Real FFprobe / FFmpeg Inspection)
# ---------------------------------------------------------------------------

def _resolve_ffmpeg() -> str:
    return shutil.which("ffmpeg") or "/Users/mizanurrahman/.local/bin/ffmpeg"


def _resolve_ffprobe() -> str:
    return shutil.which("ffprobe") or "/Users/mizanurrahman/.local/bin/ffprobe"


def _word_error_rate(reference: str, hypothesis: str) -> tuple[float, float]:
    """Compute real WER and CER between reference script and transcribed text."""
    ref_norm = unicodedata.normalize("NFC", re.sub(r"[^\w\u0980-\u09ff\s]", " ", reference or "").lower())
    hyp_norm = unicodedata.normalize("NFC", re.sub(r"[^\w\u0980-\u09ff\s]", " ", hypothesis or "").lower())
    ref_w = ref_norm.split()
    hyp_w = hyp_norm.split()

    def _lev(a: list[Any] | str, b: list[Any] | str) -> int:
        if not a:
            return len(b)
        if not b:
            return len(a)
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a, 1):
            curr = [i]
            for j, cb in enumerate(b, 1):
                cost = 0 if ca == cb else 1
                curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
            prev = curr
        return prev[-1]

    wer = _lev(ref_w, hyp_w) / max(1, len(ref_w)) if ref_w else 0.0
    ref_c = ref_norm.replace(" ", "")
    hyp_c = hyp_norm.replace(" ", "")
    cer = _lev(ref_c, hyp_c) / max(1, len(ref_c)) if ref_c else 0.0
    return round(min(1.0, wer), 4), round(min(1.0, cer), 4)


class VoiceQualityInspector:
    """Performs real measurable audio & speech-alignment QA on generated narration."""

    def __init__(self, target_score: int = 95, min_pass_score: int = 80) -> None:
        self.target_score = max(70, min(100, int(target_score)))
        self.min_pass_score = max(60, min(self.target_score, int(min_pass_score)))

    def inspect_audio(
        self,
        audio_path: Path,
        *,
        expected_text: str = "",
        provider: str = "edge_tts",
        locale: str = "bn-BD",
        transcript_text: str | None = None,
    ) -> dict[str, Any]:
        """Measure real acoustic metrics via ffprobe & ffmpeg filters (zero fabricated scores)."""
        path = Path(audio_path)
        if not path.is_file() or path.stat().st_size < 128:
            return {
                "audio_path": str(path),
                "provider": provider,
                "locale": locale,
                "score": 0,
                "target_score": self.target_score,
                "passed": False,
                "critical_errors": ["missing_or_empty_audio_file"],
                "metrics": {},
                "checked_at": datetime.now(timezone.utc).isoformat(),
            }

        ffprobe = _resolve_ffprobe()
        ffmpeg = _resolve_ffmpeg()
        metrics: dict[str, Any] = {"file_size_bytes": path.stat().st_size}
        issues: list[str] = []
        critical: list[str] = []

        # 1. FFprobe stream metadata
        probe = subprocess.run(
            [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        duration = 0.0
        sample_rate = 0
        channels = 0
        codec_name = ""
        if probe.returncode == 0:
            try:
                pdata = json.loads(probe.stdout or "{}")
                duration = float((pdata.get("format") or {}).get("duration") or 0.0)
                for st in pdata.get("streams") or []:
                    if st.get("codec_type") == "audio":
                        sample_rate = int(st.get("sample_rate") or 0)
                        channels = int(st.get("channels") or 0)
                        codec_name = str(st.get("codec_name") or "")
                        if duration <= 0 and st.get("duration"):
                            duration = float(st["duration"])
                        break
            except (ValueError, TypeError):
                pass
        else:
            critical.append("ffprobe_decode_failed")

        metrics.update(
            duration_sec=round(duration, 3),
            sample_rate_hz=sample_rate,
            channels=channels,
            codec=codec_name,
        )
        if duration < 0.25:
            critical.append("audio_too_short_or_corrupt")

        # 2. FFmpeg volumedetect + silencedetect + ebur128 loudness measurement
        vol_proc = subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-i",
                str(path),
                "-af",
                "volumedetect,silencedetect=noise=-42dB:d=0.6,ebur128=peak=true",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        stderr = vol_proc.stderr or ""
        mean_vol_m = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", stderr)
        max_vol_m = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", stderr)
        lufs_matches = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", stderr)
        tp_matches = re.findall(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", stderr)
        silence_durs = [float(x) for x in re.findall(r"silence_duration:\s*(\d+(?:\.\d+)?)", stderr)]

        mean_db = float(mean_vol_m.group(1)) if mean_vol_m else -90.0
        max_db = float(max_vol_m.group(1)) if max_vol_m else -90.0
        integrated_lufs = float(lufs_matches[-1]) if lufs_matches else mean_db
        true_peak_db = float(tp_matches[-1]) if tp_matches else max_db
        total_silence = sum(silence_durs)
        max_silence_gap = max(silence_durs) if silence_durs else 0.0
        silence_ratio = round(total_silence / max(0.1, duration), 3) if duration > 0 else 1.0

        metrics.update(
            mean_volume_db=round(mean_db, 2),
            max_volume_db=round(max_db, 2),
            integrated_lufs=round(integrated_lufs, 2),
            true_peak_dbfs=round(true_peak_db, 2),
            silence_total_sec=round(total_silence, 2),
            max_silence_gap_sec=round(max_silence_gap, 2),
            silence_ratio=silence_ratio,
        )

        # 3. Start score from real measurable deductions (100 = studio-grade clean neural audio)
        score = 100.0

        # Provider naturalness baseline penalty (blocks robotic system TTS)
        prov_meta = VOICE_PROVIDER_CATALOG.get(provider)
        if not prov_meta:
            score -= 45.0
            critical.append(f"unverified_or_robotic_provider:{provider}")
        else:
            lang_q = prov_meta["bn_quality"] if locale.lower().startswith("bn") else prov_meta["en_quality"]
            if lang_q < 70:
                score -= 25.0
                critical.append(f"provider_weak_for_locale:{provider}:{locale}")
            elif lang_q < 90:
                score -= (90 - lang_q) * 0.4

        # Inaudible / silent check
        if max_db < -40.0 or mean_db < -55.0:
            score -= 60.0
            critical.append("inaudible_or_silent_audio")

        # Clipping check
        if max_db >= -0.05 or true_peak_db > 0.0:
            score -= 10.0
            issues.append(f"audio_clipping_detected (peak={true_peak_db:.2f} dBFS)")

        # Loudness compliance (target -14 LUFS)
        lufs_diff = abs(integrated_lufs - (-14.0))
        if lufs_diff > 10.0:
            score -= 10.0
            issues.append(f"loudness_far_from_target ({integrated_lufs:.1f} LUFS vs -14 LUFS)")
        elif lufs_diff > 4.0:
            score -= 4.0
            issues.append(f"loudness_needs_normalization ({integrated_lufs:.1f} LUFS)")

        # Excessive unnatural silence
        if max_silence_gap > 3.2:
            score -= 12.0
            issues.append(f"unnatural_long_pause ({max_silence_gap:.2f}s)")
        if silence_ratio > 0.45:
            score -= 15.0
            issues.append(f"excessive_silence_ratio ({silence_ratio:.0%})")
        elif silence_ratio > 0.30:
            score -= 5.0
            issues.append(f"high_silence_ratio ({silence_ratio:.0%})")

        # Sample rate check
        if sample_rate and sample_rate < 22050:
            score -= 8.0
            issues.append(f"low_sample_rate ({sample_rate} Hz)")

        # Speech rate sanity vs expected text
        words = [w for w in re.split(r"\s+", (expected_text or "").strip()) if w]
        if words and duration > 0.5:
            wpm = (len(words) / duration) * 60.0
            metrics["estimated_wpm"] = round(wpm, 1)
            if wpm > 260:
                score -= 12.0
                issues.append(f"speech_too_fast ({wpm:.0f} wpm)")
            elif wpm < 55 and len(words) >= 5:
                score -= 8.0
                issues.append(f"speech_too_slow ({wpm:.0f} wpm)")

        # Optional Whisper transcription accuracy check
        if transcript_text is not None and expected_text.strip():
            wer, cer = _word_error_rate(expected_text, transcript_text)
            metrics["whisper_wer"] = wer
            metrics["whisper_cer"] = cer
            if wer > 0.35:
                score -= 20.0
                issues.append(f"high_transcription_mismatch (WER={wer:.2f})")
            elif wer > 0.15:
                score -= 8.0
                issues.append(f"moderate_transcription_mismatch (WER={wer:.2f})")

        final_score = max(0, min(100, int(round(score))))
        passed = (not critical) and final_score >= self.min_pass_score
        return {
            "audio_path": str(path),
            "provider": provider,
            "locale": locale,
            "score": final_score,
            "target_score": self.target_score,
            "min_pass_score": self.min_pass_score,
            "passed": passed,
            "critical_errors": critical,
            "issues": issues,
            "metrics": metrics,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }


# ---------------------------------------------------------------------------
# Studio Audio Mastering (FFmpeg -14 LUFS / -1 dBTP / 48 kHz WAV)
# ---------------------------------------------------------------------------

def master_voice_audio(
    input_path: Path,
    output_wav: Path,
    *,
    target_lufs: float = -14.0,
    true_peak_db: float = -1.0,
    sample_rate: int = 48000,
    pause_before_ms: int = 0,
    pause_after_ms: int = 0,
) -> dict[str, Any]:
    """Master speech audio to studio 48 kHz PCM WAV (-14 LUFS, -1 dBTP) with gentle clarity EQ."""
    ffmpeg = _resolve_ffmpeg()
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = output_wav.with_suffix(".master.tmp.wav")

    # Gentle broadcast voice chain: highpass rumble cut, subtle clarity shelf, gentle comp, loudnorm
    filters: list[str] = [
        "highpass=f=75",
        "equalizer=f=3200:t=q:w=1.4:g=1.8",
        "acompressor=threshold=-20dB:ratio=2.2:attack=15:release=180:makeup=1",
        f"loudnorm=I={target_lufs}:TP={true_peak_db}:LRA=9",
    ]
    if pause_before_ms > 0:
        filters.append(f"adelay={int(pause_before_ms)}|{int(pause_before_ms)}")
    if pause_after_ms > 0:
        filters.append(f"apad=pad_dur={pause_after_ms / 1000.0:.3f}")

    cmd = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-i",
        str(input_path),
        "-af",
        ",".join(filters),
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(tmp_wav),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if res.returncode != 0 or not tmp_wav.is_file() or tmp_wav.stat().st_size < 128:
        tmp_wav.unlink(missing_ok=True)
        raise RuntimeError(f"FFmpeg voice mastering failed: {(res.stderr or '')[-300:]}")
    tmp_wav.replace(output_wav)
    return {
        "ok": True,
        "output_wav": str(output_wav),
        "sample_rate": sample_rate,
        "target_lufs": target_lufs,
        "true_peak_db": true_peak_db,
        "size_bytes": output_wav.stat().st_size,
    }


def concat_scene_wavs(scene_wavs: list[Path], master_wav: Path, *, sample_rate: int = 48000) -> dict[str, Any]:
    """Concatenate mastered scene WAVs cleanly into one master_voiceover.wav with exact timeline offsets."""
    if not scene_wavs:
        raise ValueError("No scene WAV files provided for concatenation.")
    ffmpeg = _resolve_ffmpeg()
    ffprobe = _resolve_ffprobe()
    master_wav.parent.mkdir(parents=True, exist_ok=True)
    concat_list = master_wav.with_suffix(".concat.txt")

    timeline: list[dict[str, Any]] = []
    cursor = 0.0
    lines: list[str] = []
    for idx, wav_path in enumerate(scene_wavs):
        p = Path(wav_path).resolve()
        lines.append(f"file '{str(p).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'")
        dur = _probe_duration(p, ffprobe)
        timeline.append(
            {
                "scene_index": idx,
                "audio_path": str(p),
                "start_sec": round(cursor, 3),
                "end_sec": round(cursor + dur, 3),
                "duration_sec": round(dur, 3),
            }
        )
        cursor += dur
    concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")

    tmp_out = master_wav.with_suffix(".tmp.wav")
    cmd = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list),
        "-af",
        "loudnorm=I=-14.0:TP=-1.0:LRA=9",
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(tmp_out),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    concat_list.unlink(missing_ok=True)
    if res.returncode != 0 or not tmp_out.is_file():
        tmp_out.unlink(missing_ok=True)
        raise RuntimeError(f"FFmpeg master voiceover concat failed: {(res.stderr or '')[-300:]}")
    tmp_out.replace(master_wav)
    return {
        "master_wav": str(master_wav),
        "total_duration_sec": round(_probe_duration(master_wav, ffprobe), 3),
        "scene_timeline": timeline,
    }


def _probe_duration(path: Path, ffprobe: str = "") -> float:
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as wf:
                return wf.getnframes() / float(max(1, wf.getframerate()))
        except (OSError, wave.Error):
            pass
    fp = ffprobe or _resolve_ffprobe()
    proc = subprocess.run(
        [fp, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    try:
        return max(0.0, float((proc.stdout or "0").strip()))
    except ValueError:
        return 0.0


# ---------------------------------------------------------------------------
# Multi-Provider Human-Like AI Voice Engine
# ---------------------------------------------------------------------------

class HumanVoiceEngine:
    """Centralized multi-provider AI voice engine with smart selection, Voice Director & QA gate."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        dictionary: PronunciationDictionary | None = None,
        inspector: VoiceQualityInspector | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.dictionary = dictionary or PronunciationDictionary()
        self.optimizer = ScriptSpeechOptimizer(self.dictionary)
        self.director = AIVoiceDirector()
        self.inspector = inspector or VoiceQualityInspector(
            target_score=self.settings.voice_target_score,
            min_pass_score=self.settings.voice_quality_min_score,
        )
        self._provider_failures: dict[str, dict[str, Any]] = {}

    def list_providers(self, locale: str = "bn-BD") -> list[dict[str, Any]]:
        """Inspect all configured and available neural voice providers with verified readiness."""
        is_bn = locale.lower().startswith("bn")
        out: list[dict[str, Any]] = []
        for pid, meta in VOICE_PROVIDER_CATALOG.items():
            configured, reason = self._provider_configured(pid)
            locale_ok = locale in meta["supported_locales"] or (is_bn and "bn-BD" in meta["supported_locales"])
            quality = meta["bn_quality"] if is_bn else meta["en_quality"]
            out.append(
                {
                    "id": pid,
                    "name": meta["name"],
                    "tier": meta["tier"],
                    "configured": configured,
                    "status_reason": reason,
                    "locale_supported": locale_ok,
                    "quality_rating": quality,
                    "commercial_ok": meta["commercial_ok"],
                    "supports_emotion": meta["supports_emotion"],
                    "supports_ssml": meta["supports_ssml"],
                    "cost_per_1k_chars_usd": meta["cost_per_1k_chars_usd"],
                    "license": meta["license"],
                    "default_voice": DEFAULT_VOICES_BY_LOCALE.get(locale, DEFAULT_VOICES_BY_LOCALE["en-US"]).get(pid, ""),
                }
            )
        return out

    def _provider_configured(self, provider_id: str) -> tuple[bool, str]:
        s = self.settings
        if provider_id == "elevenlabs":
            return (bool(s.elevenlabs_api_key), "API key configured" if s.elevenlabs_api_key else "Missing ELEVENLABS_API_KEY")
        if provider_id == "openai_tts":
            return (bool(s.openai_api_key), "API key configured" if s.openai_api_key else "Missing OPENAI_API_KEY")
        if provider_id == "azure_tts":
            ok = bool(s.azure_speech_key and s.azure_speech_region)
            return (ok, f"Region {s.azure_speech_region}" if ok else "Missing AZURE_SPEECH_KEY")
        if provider_id == "gemini_tts":
            ok = bool(s.all_gemini_keys())
            return (ok, f"{len(s.all_gemini_keys())} Gemini key(s)" if ok else "Missing GEMINI_API_KEY")
        if provider_id == "google_cloud_tts":
            return (bool(s.google_cloud_tts_key), "API key configured" if s.google_cloud_tts_key else "Missing GOOGLE_CLOUD_TTS_KEY")
        if provider_id == "cartesia":
            return (bool(s.cartesia_api_key), "API key configured" if s.cartesia_api_key else "Missing CARTESIA_API_KEY")
        if provider_id == "edge_tts":
            try:
                import edge_tts  # noqa: F401
                return (True, "edge-tts neural client installed")
            except ImportError:
                return (False, "edge-tts package not installed")
        if provider_id == "kokoro_local":
            return (bool(s.kokoro_tts_url), s.kokoro_tts_url or "KOKORO_TTS_URL not set")
        if provider_id == "coqui_xtts":
            return (bool(s.coqui_xtts_url), s.coqui_xtts_url or "COQUI_XTTS_URL not set")
        if provider_id == "piper_local":
            ok = bool(shutil.which("piper") and s.piper_model_path and Path(s.piper_model_path).is_file())
            return (ok, s.piper_model_path if ok else "piper binary or PIPER_MODEL_PATH missing")
        return (False, "Unknown provider")

    def audit_existing_voice_system(self) -> dict[str, Any]:
        """Audit current voice pipeline for robotic narration causes and readiness."""
        bn_provs = self.list_providers("bn-BD")
        en_provs = self.list_providers("en-US")
        ready_bn = [p["id"] for p in bn_provs if p["configured"] and p["locale_supported"] and p["quality_rating"] >= 80]
        ready_en = [p["id"] for p in en_provs if p["configured"] and p["locale_supported"] and p["quality_rating"] >= 80]
        return {
            "audited_at": datetime.now(timezone.utc).isoformat(),
            "voice_engine_mode": self.settings.voice_engine_mode,
            "quality_target_score": self.settings.voice_target_score,
            "quality_min_score": self.settings.voice_quality_min_score,
            "robotic_fallback_blocked": True,
            "root_causes_fixed": [
                "Added Script-to-Speech normalization for bn-BD numbers, currencies, percentages, acronyms & code-switching",
                "Added persistent Pronunciation Dictionary (bn-BD & English) before synthesis",
                "Added AIVoiceDirector for scene-level emotional pacing, emphasis, speed & pause control",
                "Added Multi-Provider Neural Voice Engine (ElevenLabs, OpenAI gpt-4o-mini-tts, Azure Neural SSML, Gemini TTS, Google Cloud Neural, Cartesia, Edge Neural, Kokoro/Piper)",
                "Added measurable FFprobe/FFmpeg Voice Quality Assurance gate + 48 kHz -14 LUFS mastering",
                "Blocked low-quality robotic system voices from production fallback",
            ],
            "ready_bn_bd_providers": ready_bn,
            "ready_en_providers": ready_en,
            "providers_bn_bd": bn_provs,
            "providers_en_us": en_provs,
        }

    def select_provider_chain(
        self,
        *,
        locale: str = "bn-BD",
        mode: str = "",
        preferred_provider: str = "",
        require_commercial: bool = False,
    ) -> list[str]:
        """Build ordered list of authorized, quality-qualified providers for the given locale and mode."""
        eff_mode = (mode or self.settings.voice_engine_mode or "auto_smart").strip().lower()
        base_order = list(VOICE_MODES.get(eff_mode, VOICE_MODES["auto_smart"]))
        if preferred_provider and preferred_provider in VOICE_PROVIDER_CATALOG:
            base_order = [preferred_provider] + [p for p in base_order if p != preferred_provider]

        is_bn = locale.lower().startswith("bn")
        selected: list[str] = []
        for pid in base_order:
            meta = VOICE_PROVIDER_CATALOG.get(pid)
            if not meta:
                continue
            configured, _ = self._provider_configured(pid)
            if not configured:
                continue
            if require_commercial and not meta["commercial_ok"]:
                continue
            lang_q = meta["bn_quality"] if is_bn else meta["en_quality"]
            if lang_q < 75:
                continue
            # Respect short cooldown on recently failed providers
            fail = self._provider_failures.get(pid)
            if fail and time.time() < float(fail.get("cooldown_until", 0)):
                continue
            selected.append(pid)
        return selected

    def synthesize_segment(
        self,
        text: str,
        output_stem: Path,
        *,
        locale: str = "",
        style: str = "documentary",
        mode: str = "",
        preferred_provider: str = "",
        voice_name: str = "",
        direction: VoiceDirection | None = None,
        master: bool = True,
        require_commercial: bool = False,
        max_attempts_per_provider: int = 2,
    ) -> dict[str, Any]:
        """Optimize text, synthesize via best qualified neural provider, master to 48kHz/-14 LUFS & run QA."""
        eff_locale = detect_script_locale(text, locale)
        opt = self.optimizer.optimize(text, locale=eff_locale)
        spoken_text = opt["spoken"]
        if not spoken_text:
            raise ValueError("Cannot synthesize empty narration segment.")

        dir_obj = direction or self.director.direct_scene(
            scene_id=output_stem.stem,
            narration=spoken_text,
            style=style,
            locale=eff_locale,
        )

        chain = self.select_provider_chain(
            locale=eff_locale,
            mode=mode,
            preferred_provider=preferred_provider,
            require_commercial=require_commercial,
        )
        if not chain:
            raise VoiceStageBlockedError(
                f"No qualified neural voice provider available for locale={eff_locale}, mode={mode or self.settings.voice_engine_mode}. "
                "Robotic system fallback is disabled.",
                report={"locale": eff_locale, "mode": mode or self.settings.voice_engine_mode, "chain": []},
            )

        output_stem = Path(output_stem)
        output_stem.parent.mkdir(parents=True, exist_ok=True)
        attempts_log: list[dict[str, Any]] = []
        best_result: dict[str, Any] | None = None

        for pid in chain:
            chosen_voice = voice_name or DEFAULT_VOICES_BY_LOCALE.get(eff_locale, DEFAULT_VOICES_BY_LOCALE["en-US"]).get(pid, "")
            for attempt in range(1, max_attempts_per_provider + 1):
                raw_path = output_stem.with_name(f"{output_stem.stem}.{pid}.raw")
                try:
                    produced_path, word_marks = self._call_provider(
                        pid,
                        spoken_text,
                        raw_path,
                        locale=eff_locale,
                        voice_name=chosen_voice,
                        direction=dir_obj,
                    )
                    final_wav = output_stem.with_suffix(".wav")
                    if master:
                        master_voice_audio(
                            produced_path,
                            final_wav,
                            pause_before_ms=dir_obj.pause_before_ms,
                            pause_after_ms=dir_obj.pause_after_ms,
                        )
                        target_audio = final_wav
                    else:
                        target_audio = produced_path

                    qa = self.inspector.inspect_audio(
                        target_audio,
                        expected_text=spoken_text,
                        provider=pid,
                        locale=eff_locale,
                    )
                    result = {
                        "ok": qa["passed"],
                        "provider": pid,
                        "voice": chosen_voice,
                        "locale": eff_locale,
                        "audio_path": str(target_audio),
                        "raw_audio_path": str(produced_path),
                        "word_marks_path": str(word_marks) if word_marks else "",
                        "duration_sec": qa["metrics"].get("duration_sec", 0.0),
                        "original_script": opt["original"],
                        "narration_script": spoken_text,
                        "normalizations": opt["normalizations"],
                        "direction": dir_obj.to_dict(),
                        "qa": qa,
                        "attempts": attempts_log + [{"provider": pid, "attempt": attempt, "score": qa["score"], "passed": qa["passed"]}],
                    }
                    attempts_log.append({"provider": pid, "attempt": attempt, "score": qa["score"], "passed": qa["passed"]})
                    if best_result is None or qa["score"] > best_result["qa"]["score"]:
                        best_result = result
                    if qa["passed"]:
                        self._provider_failures.pop(pid, None)
                        return result
                except Exception as exc:
                    attempts_log.append({"provider": pid, "attempt": attempt, "error": str(exc)})
                    logger.warning("Voice provider %s attempt %d failed: %s", pid, attempt, exc)
                    if attempt >= max_attempts_per_provider:
                        self._provider_failures[pid] = {
                            "error": str(exc),
                            "cooldown_until": time.time() + 120,
                        }

        # Never silently accept critically broken audio
        if best_result and not best_result["qa"].get("critical_errors") and best_result["qa"]["score"] >= self.inspector.min_pass_score:
            return best_result

        raise VoiceStageBlockedError(
            f"Voice stage blocked: all qualified providers failed quality gate (min={self.inspector.min_pass_score}).",
            report={"locale": eff_locale, "attempts": attempts_log, "best": best_result},
        )

    def synthesize_project_scenes(
        self,
        scenes: list[dict[str, Any]],
        project_dir: Path,
        *,
        locale: str = "",
        style: str = "documentary",
        mode: str = "",
        preferred_provider: str = "",
        voice_name: str = "",
        reuse_existing: bool = True,
    ) -> dict[str, Any]:
        """Generate per-scene human-like voiceovers, assemble master_voiceover.wav & save QA report."""
        pdir = Path(project_dir)
        scripts_dir = pdir / "scripts"
        vo_dir = pdir / "voiceover"
        scenes_dir = vo_dir / "scenes"
        reports_dir = pdir / "reports"
        for d in (scripts_dir, vo_dir, scenes_dir, reports_dir):
            d.mkdir(parents=True, exist_ok=True)

        full_orig = "\n\n".join(str(sc.get("narration") or "").strip() for sc in scenes if sc.get("narration"))
        eff_locale = detect_script_locale(full_orig, locale)

        scene_results: list[dict[str, Any]] = []
        scene_wavs: list[Path] = []
        orig_lines: list[str] = []
        spoken_lines: list[str] = []
        total = len(scenes)

        for idx, sc in enumerate(scenes):
            sid = str(sc.get("scene_id") or f"scene_{idx + 1:02d}")
            narration = str(sc.get("narration") or "").strip()
            if not narration:
                continue
            section = str(sc.get("section") or sc.get("purpose") or f"Scene {idx + 1}")
            stem = scenes_dir / sid
            wav_file = stem.with_suffix(".wav")
            meta_file = stem.with_suffix(".json")

            if reuse_existing and wav_file.is_file() and meta_file.is_file():
                try:
                    cached = json.loads(meta_file.read_text(encoding="utf-8"))
                    if cached.get("original_script") == unicodedata.normalize("NFC", narration) and cached.get("qa", {}).get("passed"):
                        scene_results.append(cached)
                        scene_wavs.append(wav_file)
                        orig_lines.append(cached["original_script"])
                        spoken_lines.append(cached["narration_script"])
                        continue
                except (OSError, ValueError):
                    pass

            direction = self.director.direct_scene(
                scene_id=sid,
                narration=narration,
                section=section,
                style=style,
                scene_index=idx,
                total_scenes=total,
                locale=eff_locale,
            )
            seg = self.synthesize_segment(
                narration,
                stem,
                locale=eff_locale,
                style=style,
                mode=mode,
                preferred_provider=preferred_provider,
                voice_name=voice_name,
                direction=direction,
                master=True,
            )
            seg["scene_id"] = sid
            seg["section"] = section
            meta_file.write_text(json.dumps(seg, ensure_ascii=False, indent=2), encoding="utf-8")
            scene_results.append(seg)
            scene_wavs.append(Path(seg["audio_path"]))
            orig_lines.append(seg["original_script"])
            spoken_lines.append(seg["narration_script"])

        if not scene_wavs:
            raise VoiceStageBlockedError("No narration scenes produced valid audio.")

        # Save dual scripts: original vs voice-optimized
        (scripts_dir / "original_script.txt").write_text("\n\n".join(orig_lines), encoding="utf-8")
        (scripts_dir / "narration_script.txt").write_text("\n\n".join(spoken_lines), encoding="utf-8")

        # Assemble master voiceover WAV
        master_wav = vo_dir / "master_voiceover.wav"
        concat_info = concat_scene_wavs(scene_wavs, master_wav)
        master_qa = self.inspector.inspect_audio(
            master_wav,
            expected_text=" ".join(spoken_lines),
            provider=scene_results[0]["provider"],
            locale=eff_locale,
        )

        # Compute aggregate Voice Quality Report
        scene_scores = [int(r["qa"]["score"]) for r in scene_results]
        avg_score = int(round(sum(scene_scores) / max(1, len(scene_scores))))
        overall_score = int(round((avg_score + master_qa["score"]) / 2.0))
        problematic = [r["scene_id"] for r in scene_results if not r["qa"]["passed"]]
        report = {
            "locale": eff_locale,
            "style": style,
            "overall_score": overall_score,
            "target_score": self.inspector.target_score,
            "min_pass_score": self.inspector.min_pass_score,
            "passed": (not problematic) and master_qa["passed"] and overall_score >= self.inspector.min_pass_score,
            "problematic_scenes": problematic,
            "providers_used": sorted({r["provider"] for r in scene_results}),
            "master_wav": str(master_wav),
            "total_duration_sec": concat_info["total_duration_sec"],
            "master_qa": master_qa,
            "scene_timeline": concat_info["scene_timeline"],
            "scenes": [
                {
                    "scene_id": r["scene_id"],
                    "provider": r["provider"],
                    "voice": r["voice"],
                    "score": r["qa"]["score"],
                    "passed": r["qa"]["passed"],
                    "duration_sec": r["duration_sec"],
                    "emotion": r["direction"]["emotion"],
                    "issues": r["qa"].get("issues", []),
                }
                for r in scene_results
            ],
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        report_path = reports_dir / "voice_quality_report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        return {
            "ok": report["passed"],
            "locale": eff_locale,
            "master_wav": str(master_wav),
            "original_script_path": str(scripts_dir / "original_script.txt"),
            "narration_script_path": str(scripts_dir / "narration_script.txt"),
            "report_path": str(report_path),
            "report": report,
            "scenes": scene_results,
            "scene_timeline": concat_info["scene_timeline"],
        }

    def regenerate_single_scene(
        self,
        project_dir: Path,
        scene_id: str,
        new_narration: str,
        *,
        locale: str = "",
        style: str = "documentary",
        preferred_provider: str = "",
        voice_name: str = "",
    ) -> dict[str, Any]:
        """Partial regeneration: re-synthesize ONLY one scene and rebuild master_voiceover.wav."""
        pdir = Path(project_dir)
        scenes_dir = pdir / "voiceover" / "scenes"
        if not scenes_dir.is_dir():
            raise FileNotFoundError(f"Scene voiceover directory not found: {scenes_dir}")

        stem = scenes_dir / scene_id
        seg = self.synthesize_segment(
            new_narration,
            stem,
            locale=locale,
            style=style,
            preferred_provider=preferred_provider,
            voice_name=voice_name,
            master=True,
        )
        seg["scene_id"] = scene_id
        stem.with_suffix(".json").write_text(json.dumps(seg, ensure_ascii=False, indent=2), encoding="utf-8")

        all_wavs = sorted(p for p in scenes_dir.glob("*.wav") if not p.name.endswith(".raw.wav"))
        master_wav = pdir / "voiceover" / "master_voiceover.wav"
        concat_info = concat_scene_wavs(all_wavs, master_wav)
        return {
            "ok": seg["ok"],
            "regenerated_scene": scene_id,
            "scene": seg,
            "master_wav": str(master_wav),
            "total_duration_sec": concat_info["total_duration_sec"],
            "scene_timeline": concat_info["scene_timeline"],
        }

    # ------------------------------------------------------------------
    # Provider Dispatch Implementations
    # ------------------------------------------------------------------

    def _call_provider(
        self,
        provider_id: str,
        text: str,
        dest_stem: Path,
        *,
        locale: str,
        voice_name: str,
        direction: VoiceDirection,
    ) -> tuple[Path, Path | None]:
        if provider_id == "elevenlabs":
            return self._synth_elevenlabs(text, dest_stem, voice_name, direction), None
        if provider_id == "openai_tts":
            return self._synth_openai(text, dest_stem, voice_name, direction), None
        if provider_id == "azure_tts":
            return self._synth_azure(text, dest_stem, locale, voice_name, direction), None
        if provider_id == "gemini_tts":
            return self._synth_gemini(text, dest_stem, voice_name, direction), None
        if provider_id == "google_cloud_tts":
            return self._synth_google_cloud(text, dest_stem, locale, voice_name, direction), None
        if provider_id == "cartesia":
            return self._synth_cartesia(text, dest_stem, voice_name), None
        if provider_id == "edge_tts":
            return self._synth_edge(text, dest_stem, voice_name, direction)
        if provider_id == "kokoro_local":
            return self._synth_kokoro(text, dest_stem, voice_name, direction), None
        if provider_id == "coqui_xtts":
            return self._synth_coqui(text, dest_stem, locale), None
        if provider_id == "piper_local":
            return self._synth_piper(text, dest_stem), None
        raise RuntimeError(f"Unsupported voice provider: {provider_id}")

    def _synth_elevenlabs(self, text: str, dest_stem: Path, voice_id: str, direction: VoiceDirection) -> Path:
        vid = voice_id or self.settings.elevenlabs_voice_id
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{vid}"
        headers = {
            "xi-api-key": self.settings.elevenlabs_api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }
        payload = {
            "text": text,
            "model_id": self.settings.elevenlabs_model or "eleven_multilingual_v2",
            "voice_settings": {
                "stability": 0.45 if direction.narrative_tension > 0.7 else 0.58,
                "similarity_boost": 0.82,
                "style": 0.35 if direction.energy_level in ("expressive", "high", "engaging_high") else 0.18,
                "use_speaker_boost": True,
            },
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=45)
        if resp.status_code >= 400:
            raise RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {resp.text[:220]}")
        out = dest_stem.with_suffix(".mp3")
        out.write_bytes(resp.content)
        return out

    def _synth_openai(self, text: str, dest_stem: Path, voice: str, direction: VoiceDirection) -> Path:
        url = "https://api.openai.com/v1/audio/speech"
        headers = {
            "Authorization": f"Bearer {self.settings.openai_api_key}",
            "Content-Type": "application/json",
        }
        model = self.settings.openai_tts_model or "gpt-4o-mini-tts"
        payload: dict[str, Any] = {
            "model": model,
            "input": text,
            "voice": voice or self.settings.openai_tts_voice or "onyx",
            "response_format": "wav",
            "speed": direction.speaking_speed,
        }
        if "gpt-4o" in model:
            payload["instructions"] = direction.delivery_instruction
        resp = requests.post(url, headers=headers, json=payload, timeout=45)
        if resp.status_code >= 400:
            raise RuntimeError(f"OpenAI TTS HTTP {resp.status_code}: {resp.text[:220]}")
        out = dest_stem.with_suffix(".wav")
        out.write_bytes(resp.content)
        return out

    def _synth_azure(self, text: str, dest_stem: Path, locale: str, voice: str, direction: VoiceDirection) -> Path:
        region = self.settings.azure_speech_region or "eastus"
        url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
        rate_pct = int(round((direction.speaking_speed - 1.0) * 100))
        rate_str = f"{rate_pct:+d}%"
        escaped = xml_escape(text)
        # Use mstts:express-as for English neural voices that support styles; clean prosody for bn-BD
        if locale.lower().startswith("en") and direction.azure_style:
            inner = (
                f"<mstts:express-as style='{xml_escape(direction.azure_style)}'>"
                f"<prosody rate='{rate_str}' pitch='{xml_escape(direction.pitch_hz)}'>{escaped}</prosody>"
                f"</mstts:express-as>"
            )
        else:
            inner = f"<prosody rate='{rate_str}' pitch='{xml_escape(direction.pitch_hz)}'>{escaped}</prosody>"
        ssml = (
            f"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' "
            f"xmlns:mstts='https://www.w3.org/2001/mstts' xml:lang='{xml_escape(locale)}'>"
            f"<voice name='{xml_escape(voice)}'>{inner}</voice></speak>"
        )
        headers = {
            "Ocp-Apim-Subscription-Key": self.settings.azure_speech_key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "riff-48khz-16bit-mono-pcm",
            "User-Agent": "EdgeAssistantStudio/2.0",
        }
        resp = requests.post(url, headers=headers, data=ssml.encode("utf-8"), timeout=45)
        if resp.status_code >= 400:
            raise RuntimeError(f"Azure Neural TTS HTTP {resp.status_code}: {resp.text[:220]}")
        out = dest_stem.with_suffix(".wav")
        out.write_bytes(resp.content)
        return out

    def _synth_gemini(self, text: str, dest_stem: Path, voice: str, direction: VoiceDirection) -> Path:
        from google import genai
        key = self.settings.active_gemini_key("gemini-3.8-flash-lite-tts")
        if not key:
            raise RuntimeError("Missing GEMINI_API_KEY")
        client = genai.Client(api_key=key, http_options={"api_version": "v1beta", "timeout": 30_000})
        stream = client.interactions.create(
            model="gemini-3.8-flash-lite-tts",
            input=[
                {
                    "type": "user_input",
                    "content": [
                        {
                            "type": "text",
                            "text": text,
                            "annotations": [{"type": "speech_metadata", "style": direction.delivery_instruction}],
                        }
                    ],
                }
            ],
            response_format={"type": "audio"},
            generation_config={"speech_config": [{"voice": voice or "Kore"}]},
            stream=True,
        )
        chunks: list[bytes] = []
        for ev in stream:
            if getattr(ev, "event_type", None) == "step.delta":
                delta = getattr(ev, "delta", None)
                if delta and getattr(delta, "type", None) == "audio" and getattr(delta, "data", None):
                    chunks.append(base64.b64decode(delta.data))
        pcm = b"".join(chunks)
        if not pcm:
            raise RuntimeError("Gemini TTS returned empty audio stream.")
        out = dest_stem.with_suffix(".wav")
        if pcm[:4] == b"RIFF":
            out.write_bytes(pcm)
        else:
            with wave.open(str(out), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(24000)
                wf.writeframes(pcm)
        return out

    def _synth_google_cloud(self, text: str, dest_stem: Path, locale: str, voice: str, direction: VoiceDirection) -> Path:
        url = f"https://texttospeech.googleapis.com/v1/text:synthesize?key={self.settings.google_cloud_tts_key}"
        lang_code = "bn-IN" if locale.lower().startswith("bn") else locale
        payload = {
            "input": {"text": text},
            "voice": {"languageCode": lang_code, "name": voice or "en-US-Neural2-D"},
            "audioConfig": {
                "audioEncoding": "LINEAR16",
                "sampleRateHertz": 48000,
                "speakingRate": direction.speaking_speed,
            },
        }
        resp = requests.post(url, json=payload, timeout=45)
        if resp.status_code >= 400:
            raise RuntimeError(f"Google Cloud TTS HTTP {resp.status_code}: {resp.text[:220]}")
        audio_b64 = resp.json().get("audioContent", "")
        if not audio_b64:
            raise RuntimeError("Google Cloud TTS returned empty audioContent.")
        out = dest_stem.with_suffix(".wav")
        out.write_bytes(base64.b64decode(audio_b64))
        return out

    def _synth_cartesia(self, text: str, dest_stem: Path, voice_id: str) -> Path:
        url = "https://api.cartesia.ai/tts/bytes"
        headers = {
            "X-API-Key": self.settings.cartesia_api_key,
            "Cartesia-Version": "2024-06-10",
            "Content-Type": "application/json",
        }
        payload = {
            "model_id": "sonic-2",
            "transcript": text,
            "voice": {"mode": "id", "id": voice_id or self.settings.cartesia_voice_id or "a0e99841-438c-4a64-b679-ae501e7d6091"},
            "output_format": {"container": "wav", "encoding": "pcm_s16le", "sample_rate": 44100},
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=45)
        if resp.status_code >= 400:
            raise RuntimeError(f"Cartesia TTS HTTP {resp.status_code}: {resp.text[:220]}")
        out = dest_stem.with_suffix(".wav")
        out.write_bytes(resp.content)
        return out

    def _synth_edge(self, text: str, dest_stem: Path, voice: str, direction: VoiceDirection) -> tuple[Path, Path | None]:
        import edge_tts

        rate_pct = int(round((direction.speaking_speed - 1.0) * 100))
        rate_str = f"{rate_pct:+d}%"
        out_mp3 = dest_stem.with_suffix(".mp3")
        marks_path = Path(str(out_mp3) + ".words")

        # Edge TTS WebSocket rejects non-zero pitch on several neural voices (close 1006); keep pitch="+0Hz"
        # and try standard non-Multilingual fallback voice name if a MultilingualNeural voice closes with 1006.
        candidates = [voice]
        if "MultilingualNeural" in voice:
            candidates.append(voice.replace("MultilingualNeural", "Neural"))
        if voice.startswith("en-US-") and "en-US-GuyNeural" not in candidates:
            candidates.append("en-US-GuyNeural")

        last_err: Exception | None = None
        for cand_voice in candidates:
            async def _run(v: str = cand_voice) -> None:
                comm = edge_tts.Communicate(text=text, voice=v, rate=rate_str)
                marks: list[str] = []
                with out_mp3.open("wb") as fh:
                    async for chunk in comm.stream():
                        ctype = chunk.get("type")
                        if ctype == "audio":
                            fh.write(chunk["data"])
                        elif ctype == "WordBoundary":
                            marks.append(json.dumps(chunk, ensure_ascii=False))
                if marks:
                    marks_path.write_text("\n".join(marks) + "\n", encoding="utf-8")

            try:
                try:
                    asyncio.get_running_loop()
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                        pool.submit(lambda: asyncio.run(_run())).result(timeout=60)
                except RuntimeError:
                    asyncio.run(_run())
                if out_mp3.is_file() and out_mp3.stat().st_size >= 128:
                    return out_mp3, marks_path if marks_path.is_file() else None
            except Exception as exc:
                last_err = exc
                logger.warning("Edge TTS voice %s failed (%s); trying next Edge candidate.", cand_voice, exc)

        raise RuntimeError(f"Edge Neural TTS failed writing {out_mp3}: {last_err}")

    def _synth_kokoro(self, text: str, dest_stem: Path, voice: str, direction: VoiceDirection) -> Path:
        url = f"{self.settings.kokoro_tts_url}/v1/audio/speech"
        resp = requests.post(
            url,
            json={"model": "kokoro", "input": text, "voice": voice or "am_adam", "speed": direction.speaking_speed, "response_format": "wav"},
            timeout=60,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Kokoro Local TTS HTTP {resp.status_code}: {resp.text[:200]}")
        out = dest_stem.with_suffix(".wav")
        out.write_bytes(resp.content)
        return out

    def _synth_coqui(self, text: str, dest_stem: Path, locale: str) -> Path:
        resp = requests.post(
            f"{self.settings.coqui_xtts_url}/tts_to_audio",
            json={"text": text, "language": locale[:2]},
            timeout=90,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Coqui XTTS HTTP {resp.status_code}: {resp.text[:200]}")
        out = dest_stem.with_suffix(".wav")
        out.write_bytes(resp.content)
        return out

    def _synth_piper(self, text: str, dest_stem: Path) -> Path:
        piper_bin = shutil.which("piper")
        if not piper_bin or not self.settings.piper_model_path:
            raise RuntimeError("Piper binary or PIPER_MODEL_PATH not configured.")
        out = dest_stem.with_suffix(".wav")
        proc = subprocess.run(
            [piper_bin, "--model", self.settings.piper_model_path, "--output_file", str(out)],
            input=text,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0 or not out.is_file():
            raise RuntimeError(f"Piper TTS failed: {(proc.stderr or '')[:200]}")
        return out
