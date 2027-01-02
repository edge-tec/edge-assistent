"""Centralized configuration and format presets for the AI video pipeline."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class FormatSpec:
    """Video resolution and Pexels orientation specification."""

    width: int
    height: int
    orientation: str  # Pexels API orientation: "portrait" | "landscape"
    fps: int = 30
    subtitle_font_size: int = 16


FORMAT_SPECS: dict[str, FormatSpec] = {
    "short": FormatSpec(
        width=1080,
        height=1920,
        orientation="portrait",
        fps=30,
        subtitle_font_size=15,
    ),
    "long": FormatSpec(
        width=1920,
        height=1080,
        orientation="landscape",
        fps=30,
        subtitle_font_size=18,
    ),
}

CONTENT_STYLES: tuple[str, ...] = (
    "Documentary",
    "Storytelling / Horror",
    "Tech Explainer",
    "Motivational",
    "News / Current Affairs",
)

GEMINI_TEXT_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
)

GEMINI_VOICES: tuple[str, ...] = (
    "Kore",
    "Puck",
    "Charon",
    "Fenrir",
    "Aoede",
    "Zephyr",
)

EDGE_VOICES: tuple[str, ...] = (
    "bn-BD-PradeepNeural",
    "bn-BD-NabanitaNeural",
    "bn-IN-BashkarNeural",
    "bn-IN-TanishaaNeural",
    "en-US-AndrewNeural",
    "en-US-AriaNeural",
    "en-US-GuyNeural",
    "en-US-JennyNeural",
)


@dataclass
class PipelineConfig:
    """Runtime configuration for an end-to-end video generation run."""

    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip())
    stock_provider: str = field(default_factory=lambda: os.getenv("STOCK_PROVIDER", "pixabay").strip().lower())
    pixabay_api_keys: str = field(default_factory=lambda: os.getenv("PIXABAY_API_KEYS", "").strip())
    pixabay_api_key: str = field(default_factory=lambda: os.getenv("PIXABAY_API_KEY", "").strip())
    pexels_api_key: str = field(default_factory=lambda: os.getenv("PEXELS_API_KEY", "").strip())
    gemini_model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"))
    gemini_tts_model: str = field(
        default_factory=lambda: os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-lite-tts")
    )
    voice_provider: str = field(default_factory=lambda: os.getenv("VOICE_PROVIDER", "gemini"))
    gemini_voice: str = field(default_factory=lambda: os.getenv("GEMINI_VOICE", "Kore"))
    cloned_voice_id: str = field(default_factory=lambda: os.getenv("CLONED_VOICE_ID", "").strip())
    edge_voice: str = field(default_factory=lambda: os.getenv("EDGE_VOICE", "bn-BD-PradeepNeural"))
    voices_dir: Path = field(default_factory=lambda: Path(os.getenv("VOICES_DIR", "voices")))
    language: str = field(default_factory=lambda: os.getenv("LANGUAGE", "Bangla"))
    content_style: str = field(default_factory=lambda: os.getenv("CONTENT_STYLE", "Documentary"))
    voice_speed: float = 1.0  # 0.85 to 1.35
    subtitle_font: str = field(default_factory=lambda: os.getenv("SUBTITLE_FONT", "Noto Sans Bengali"))
    subtitle_style: str = "viral"  # "viral" (word-by-word ASS) | "classic" (bottom SRT)
    subtitle_position: str = "bottom"  # "bottom" | "center"
    subtitle_highlight_color: str = "yellow"  # "yellow" | "cyan" | "green" | "white"
    ai_visuals_mode: str = "fallback"  # "fallback" | "always" | "off"
    gemini_image_model: str = field(
        default_factory=lambda: os.getenv("GEMINI_IMAGE_MODEL", "gemini-nano-banana-2.1")
    )
    enable_transitions: bool = True
    transition_duration: float = 0.35
    bgm_path: Path | None = None
    bgm_volume: float = 0.22
    bgm_ducking: bool = True
    watermark_path: Path | None = None
    watermark_position: str = "top-right"  # "top-right" | "top-left" | "bottom-right" | "bottom-left"
    watermark_opacity: float = 0.75
    telegram_bot_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", "").strip())
    telegram_chat_id: str = field(default_factory=lambda: os.getenv("TELEGRAM_CHAT_ID", "").strip())
    auto_send_telegram: bool = field(
        default_factory=lambda: os.getenv("AUTO_SEND_TELEGRAM", "false").lower() in ("1", "true", "yes")
    )
    webhook_url: str = field(default_factory=lambda: os.getenv("WEBHOOK_URL", "").strip())
    output_dir: Path = field(default_factory=lambda: Path(os.getenv("OUTPUT_DIR", "output")))
    burn_subtitles: bool = True
    keep_temp_files: bool = False
    request_timeout: int = 30

    @property
    def active_stock_api_key(self) -> str:
        """Return the API key for the selected stock footage provider."""
        if self.stock_provider == "pixabay":
            return ",".join(filter(None,(self.pixabay_api_key,self.pixabay_api_keys)))
        return self.pexels_api_key

    def validate(self) -> None:
        """Ensure required API keys are present before running the pipeline."""
        missing: list[str] = []
        if not self.gemini_api_key:
            missing.append("GEMINI_API_KEY")
        if self.stock_provider == "pixabay" and not self.active_stock_api_key:
            missing.append("PIXABAY_API_KEY")
        elif self.stock_provider == "pexels" and not self.pexels_api_key:
            missing.append("PEXELS_API_KEY")
        elif self.stock_provider not in ("pixabay", "pexels"):
            raise ValueError(f"Unsupported stock_provider: '{self.stock_provider}'. Use 'pixabay' or 'pexels'.")
        if missing:
            raise ValueError(
                f"Missing required API key(s): {', '.join(missing)}. "
                "Set them in your environment, .env file, or UI sidebar."
            )
