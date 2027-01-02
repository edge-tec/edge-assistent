"""Centralized environment settings and rotating file logging setup."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    """Application settings loaded from environment variables / .env."""

    # Explicit overrides are used for isolated tests and local-only render jobs.
    dry_run: bool | None = None
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO").upper())
    log_file: Path = field(default_factory=lambda: Path(os.getenv("LOG_FILE", "logs/app.log")))
    db_path: Path = field(default_factory=lambda: Path(os.getenv("DB_PATH", "database/video_brain.db")))
    output_dir: Path = field(default_factory=lambda: Path(os.getenv("OUTPUT_DIR", "output")))
    # Media & Visual Quality Settings
    bgm_path: Path | None = field(
        default_factory=lambda: Path(os.getenv("BGM_PATH")) if os.getenv("BGM_PATH", "").strip() else None
    )
    watermark_path: Path | None = field(
        default_factory=lambda: Path(os.getenv("WATERMARK_PATH")) if os.getenv("WATERMARK_PATH", "").strip() else None
    )
    subtitle_style: str = field(default_factory=lambda: os.getenv("SUBTITLE_STYLE", "viral").strip().lower())
    subtitle_position: str = field(default_factory=lambda: os.getenv("SUBTITLE_POSITION", "bottom").strip().lower())
    subtitle_highlight_color: str = field(
        default_factory=lambda: os.getenv("SUBTITLE_HIGHLIGHT_COLOR", "yellow").strip().lower()
    )
    footage_only: bool = field(default_factory=lambda: _as_bool(os.getenv("FOOTAGE_ONLY"), default=True))
    transition: str = field(default_factory=lambda: os.getenv("VIDEO_TRANSITION", "auto").strip().lower())
    video_profile: str = "auto"
    video_skill: str | None = None  # None inherits the saved default, empty explicitly disables it.
    ai_visuals_mode: str = field(default_factory=lambda: os.getenv("AI_VISUALS_MODE", "fallback").strip().lower())
    use_cloned_voice: bool = field(default_factory=lambda: _as_bool(os.getenv("USE_CLONED_VOICE"), default=False))
    voices_dir: Path = field(default_factory=lambda: Path(os.getenv("VOICES_DIR", "voices")))

    # Channel Identity
    channel_niche: str = field(
        default_factory=lambda: os.getenv("CHANNEL_NICHE", "AI, Tech Automation & Documentary")
    )
    content_language: str = field(default_factory=lambda: os.getenv("CONTENT_LANGUAGE", "English"))
    trend_region: str = field(default_factory=lambda: os.getenv("TREND_REGION", "US").upper())
    tts_voice: str = field(default_factory=lambda: os.getenv("TTS_VOICE", "en-US-AndrewNeural"))

    # Gemini AI Brain (Single primary key + optional comma/newline-separated backup keys for auto-rotation)
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip())
    gemini_api_keys: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEYS", "").strip())
    gemini_model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip())

    # Multi-Provider AI Failover (OpenAI, Anthropic, DeepSeek, xAI Grok, Groq, OpenRouter, Cerebras, Mistral, HF, Ollama, Custom)
    ai_primary_provider: str = field(default_factory=lambda: os.getenv("AI_PRIMARY_PROVIDER", "gemini").strip().lower())
    ai_provider_priority: str = field(
        default_factory=lambda: os.getenv(
            "AI_PROVIDER_PRIORITY",
            "gemini,openai,anthropic,deepseek,grok,groq,cerebras,openrouter,mistral,huggingface,inhouse_ollama,custom",
        ).strip()
    )
    ai_daily_budget_usd: float = field(default_factory=lambda: float(os.getenv("AI_DAILY_BUDGET_USD", "10.0")))
    ai_monthly_budget_usd: float = field(default_factory=lambda: float(os.getenv("AI_MONTHLY_BUDGET_USD", "100.0")))
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", "").strip())
    openai_model: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip())
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", "").strip())
    anthropic_model: str = field(default_factory=lambda: os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest").strip())
    deepseek_api_key: str = field(default_factory=lambda: os.getenv("DEEPSEEK_API_KEY", "").strip())
    deepseek_model: str = field(default_factory=lambda: os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip())
    custom_llm_url: str = field(default_factory=lambda: os.getenv("CUSTOM_LLM_URL", "").strip().rstrip("/"))
    custom_llm_key: str = field(default_factory=lambda: os.getenv("CUSTOM_LLM_KEY", "").strip())
    custom_llm_model: str = field(default_factory=lambda: os.getenv("CUSTOM_LLM_MODEL", "").strip())
    grok_api_key: str = field(default_factory=lambda: os.getenv("GROK_API_KEY", "").strip())
    grok_model: str = field(default_factory=lambda: os.getenv("GROK_MODEL", "grok-3-mini").strip())
    groq_api_key: str = field(default_factory=lambda: os.getenv("GROQ_API_KEY", "").strip())
    groq_model: str = field(default_factory=lambda: os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip())
    openrouter_api_key: str = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", "").strip())
    openrouter_model: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free").strip()
    )
    cerebras_api_key: str = field(default_factory=lambda: os.getenv("CEREBRAS_API_KEY", "").strip())
    cerebras_model: str = field(default_factory=lambda: os.getenv("CEREBRAS_MODEL", "llama-3.3-70b").strip())
    mistral_api_key: str = field(default_factory=lambda: os.getenv("MISTRAL_API_KEY", "").strip())
    mistral_model: str = field(default_factory=lambda: os.getenv("MISTRAL_MODEL", "mistral-small-latest").strip())
    hf_api_key: str = field(default_factory=lambda: os.getenv("HF_API_KEY", "").strip())
    hf_model: str = field(default_factory=lambda: os.getenv("HF_MODEL", "Qwen/Qwen2.5-72B-Instruct").strip())
    inhouse_llm_enabled: bool = field(
        default_factory=lambda: _as_bool(os.getenv("INHOUSE_LLM_ENABLED"), default=False)
    )
    inhouse_llm_url: str = field(
        default_factory=lambda: os.getenv("INHOUSE_LLM_URL", "http://127.0.0.1:11434/v1").strip().rstrip("/")
    )
    inhouse_llm_model: str = field(default_factory=lambda: os.getenv("INHOUSE_LLM_MODEL", "qwen2.5:7b").strip())

    voice_fallback_url: str = field(default_factory=lambda: os.getenv("VOICE_FALLBACK_URL", "").strip())
    voice_fallback_model: str = field(default_factory=lambda: os.getenv("VOICE_FALLBACK_MODEL", "").strip())
    voice_fallback_key: str = field(default_factory=lambda: os.getenv("VOICE_FALLBACK_KEY", "").strip())
    voice_fallback_stt: str = field(default_factory=lambda: os.getenv("VOICE_FALLBACK_STT", "").strip())

    # Advanced Multi-Provider Human-Like Voice Engine & Subtitle/Hybrid Render Settings
    voice_engine_mode: str = field(
        default_factory=lambda: os.getenv("VOICE_ENGINE_MODE", "auto_smart").strip().lower()
    )
    voice_quality_min_score: int = field(
        default_factory=lambda: int(os.getenv("VOICE_QUALITY_MIN_SCORE", "85"))
    )
    voice_target_score: int = field(
        default_factory=lambda: int(os.getenv("VOICE_TARGET_SCORE", "95"))
    )
    elevenlabs_api_key: str = field(default_factory=lambda: os.getenv("ELEVENLABS_API_KEY", "").strip())
    elevenlabs_voice_id: str = field(
        default_factory=lambda: os.getenv("ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJgB").strip()
    )
    elevenlabs_model: str = field(
        default_factory=lambda: os.getenv("ELEVENLABS_MODEL", "eleven_multilingual_v2").strip()
    )
    openai_tts_model: str = field(
        default_factory=lambda: os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts").strip()
    )
    openai_tts_voice: str = field(default_factory=lambda: os.getenv("OPENAI_TTS_VOICE", "onyx").strip())
    google_cloud_tts_key: str = field(default_factory=lambda: os.getenv("GOOGLE_CLOUD_TTS_KEY", "").strip())
    azure_speech_key: str = field(default_factory=lambda: os.getenv("AZURE_SPEECH_KEY", "").strip())
    azure_speech_region: str = field(default_factory=lambda: os.getenv("AZURE_SPEECH_REGION", "eastus").strip())
    cartesia_api_key: str = field(default_factory=lambda: os.getenv("CARTESIA_API_KEY", "").strip())
    cartesia_voice_id: str = field(default_factory=lambda: os.getenv("CARTESIA_VOICE_ID", "").strip())
    kokoro_tts_url: str = field(default_factory=lambda: os.getenv("KOKORO_TTS_URL", "").strip().rstrip("/"))
    coqui_xtts_url: str = field(default_factory=lambda: os.getenv("COQUI_XTTS_URL", "").strip().rstrip("/"))
    piper_model_path: str = field(default_factory=lambda: os.getenv("PIPER_MODEL_PATH", "").strip())
    whisper_backend: str = field(default_factory=lambda: os.getenv("WHISPER_BACKEND", "auto").strip().lower())
    whisper_model: str = field(default_factory=lambda: os.getenv("WHISPER_MODEL", "whisper-large-v3-turbo").strip())
    ffmpeg_hwaccel: str = field(default_factory=lambda: os.getenv("FFMPEG_HWACCEL", "auto").strip().lower())
    hyperframes_enabled: bool = field(
        default_factory=lambda: _as_bool(os.getenv("HYPERFRAMES_ENABLED"), default=True)
    )

    # Stock Footage & Free Media APIs
    pexels_api_key: str = field(default_factory=lambda: os.getenv("PEXELS_API_KEY", "").strip())
    pixabay_api_keys: str = field(default_factory=lambda: os.getenv("PIXABAY_API_KEYS", "").strip())
    pixabay_api_key: str = field(default_factory=lambda: os.getenv("PIXABAY_API_KEY", "").strip())
    unsplash_access_key: str = field(default_factory=lambda: os.getenv("UNSPLASH_ACCESS_KEY", "").strip())
    freesound_api_key: str = field(default_factory=lambda: os.getenv("FREESOUND_API_KEY", "").strip())
    enable_wikimedia_commons: bool = field(
        default_factory=lambda: _as_bool(os.getenv("ENABLE_WIKIMEDIA_COMMONS"), default=True)
    )
    enable_openverse: bool = field(
        default_factory=lambda: _as_bool(os.getenv("ENABLE_OPENVERSE"), default=True)
    )

    # YouTube APIs
    youtube_api_key: str = field(default_factory=lambda: os.getenv("YOUTUBE_API_KEY", "").strip())
    youtube_channel_id: str = field(default_factory=lambda: os.getenv("YOUTUBE_CHANNEL_ID", "").strip())
    youtube_client_secrets_file: Path = field(
        default_factory=lambda: Path(
            os.getenv("YOUTUBE_CLIENT_SECRETS_FILE", "credentials/youtube_client_secrets.json")
        )
    )
    youtube_token_file: Path = field(
        default_factory=lambda: Path(os.getenv("YOUTUBE_TOKEN_FILE", "credentials/youtube_token.json"))
    )

    # Meta Graph API (Facebook Page, Instagram Business & Webhooks)
    fb_page_id: str = field(default_factory=lambda: os.getenv("FB_PAGE_ID", "").strip())
    fb_page_access_token: str = field(default_factory=lambda: os.getenv("FB_PAGE_ACCESS_TOKEN", "").strip())
    ig_business_account_id: str = field(default_factory=lambda: os.getenv("IG_BUSINESS_ACCOUNT_ID", "").strip())
    meta_webhook_verify_token: str = field(
        default_factory=lambda: os.getenv("META_WEBHOOK_VERIFY_TOKEN", "change_me_verify_token").strip()
    )
    meta_app_secret: str = field(default_factory=lambda: os.getenv("META_APP_SECRET", "").strip())

    # Official ToLet24 Facebook Page Assistant (Edge API v1)
    tolet24_fb_assistant: bool = field(
        default_factory=lambda: _as_bool(os.getenv("TOLET24_FB_ASSISTANT"), default=True)
    )
    tolet24_api_base: str = field(
        default_factory=lambda: os.getenv("TOLET24_API_BASE", "http://localhost:4000").strip().rstrip("/")
    )
    tolet24_env: str = field(
        default_factory=lambda: os.getenv("TOLET24_ENV", "production").strip().lower()
    )
    tolet24_search_url: str = field(default_factory=lambda: os.getenv("TOLET24_SEARCH_URL", "").strip())
    tolet24_knowledge_url: str = field(default_factory=lambda: os.getenv("TOLET24_KNOWLEDGE_URL", "").strip())
    tolet24_api_key: str = field(default_factory=lambda: os.getenv("TOLET24_API_KEY", "").strip())
    tolet24_webhook_secret: str = field(default_factory=lambda: os.getenv("TOLET24_WEBHOOK_SECRET", "").strip())

    # TikTok Content Posting API v2
    tiktok_access_token: str = field(default_factory=lambda: os.getenv("TIKTOK_ACCESS_TOKEN", "").strip())

    # WhatsApp Business Cloud API (Meta Graph API v21.0)
    whatsapp_phone_number_id: str = field(default_factory=lambda: os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip())
    whatsapp_access_token: str = field(default_factory=lambda: os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip())
    whatsapp_broadcast_to: str = field(default_factory=lambda: os.getenv("WHATSAPP_BROADCAST_TO", "").strip())
    whatsapp_verify_token: str = field(
        default_factory=lambda: os.getenv("WHATSAPP_VERIFY_TOKEN", "edge_whatsapp_verify").strip()
    )

    # Telegram & Public Base URL (for Instagram Reels HTTPS media hosting on Hostvra)
    telegram_bot_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", "").strip())
    telegram_chat_id: str = field(default_factory=lambda: os.getenv("TELEGRAM_CHAT_ID", "").strip())
    public_base_url: str = field(default_factory=lambda: os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/"))

    # Anti-Spam Reply Delays
    reply_delay_min_sec: int = field(default_factory=lambda: int(os.getenv("REPLY_DELAY_MIN_SEC", "30")))
    reply_delay_max_sec: int = field(default_factory=lambda: int(os.getenv("REPLY_DELAY_MAX_SEC", "60")))

    def __post_init__(self):
        if self.dry_run is None:
            requested = os.getenv("DRY_RUN", "true").strip().lower() in ("0", "no", "false", "off")
            self.dry_run = not (requested and self.live_ready())
        if self.use_cloned_voice:
            import json
            try:
                profiles = json.loads((self.voices_dir / "profiles.json").read_text(encoding="utf-8"))
                self.use_cloned_voice = any(isinstance(p, dict) and str(p.get("voice_id") or "").strip()
                                            for p in profiles) if isinstance(profiles, list) else False
            except (OSError, ValueError):
                self.use_cloned_voice = False

    def all_pixabay_keys(self):
        from modules.pixabay import keys
        return keys(self.pixabay_api_key,self.pixabay_api_keys)

    def all_gemini_keys(self) -> list[str]:
        """Return deduplicated ordered list of primary + backup Gemini API keys for auto-rotation."""
        import re
        raw_parts = [self.gemini_api_key, self.gemini_api_keys]
        keys: list[str] = []
        seen: set[str] = set()
        for blob in raw_parts:
            if not blob:
                continue
            for item in re.split(r"[\s,;]+", blob.strip()):
                k = item.strip()
                if k and k not in seen:
                    seen.add(k)
                    keys.append(k)
        return keys

    def active_gemini_key(self, model: str = "") -> str:
        """Pick the first Gemini key not currently in cooldown (or the one with shortest cooldown)."""
        keys = self.all_gemini_keys()
        if not keys:
            return ""
        if len(keys) == 1:
            return keys[0]
        from modules import gemini_limits
        target_model = (model or self.gemini_model or "gemini-3.5-flash-lite").strip()
        best_key = keys[0]
        best_wait: int | None = None
        for k in keys:
            wait = gemini_limits.remaining(k, target_model, path=self.db_path)
            if wait == 0:
                return k
            if best_wait is None or wait < best_wait:
                best_wait = wait
                best_key = k
        return best_key

    def live_ready(self):
        from modules import access, owner_voice
        voice_ok = owner_voice.ready(self) or _as_bool(os.getenv("ALLOW_LIVE_WITHOUT_VOICE_GUARD"), default=False)
        return (not access.local_skip_auth() and voice_ok and access.configured())

    def ensure_dirs(self) -> None:
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)


def live_settings() -> Settings:
    """Read changes saved in the project dashboard for each new API request."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=True)
    return Settings()


class _AccessPathFilter(logging.Filter):
    """Keep verification tokens and OAuth codes out of Uvicorn HTTP access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            record.args = (*args[:2], args[2].partition("?")[0], *args[3:])
        return True


def setup_logging(settings: Settings | None = None) -> logging.Logger:
    """Configure root logging with rotating file handler (logs/app.log) and console output."""
    cfg = settings or Settings()
    cfg.ensure_dirs()

    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _AccessPathFilter) for f in access.filters):
        access.addFilter(_AccessPathFilter())
    root = logging.getLogger()
    if root.handlers:
        return root

    level = getattr(logging, cfg.log_level, logging.INFO)
    root.setLevel(level)

    fmt = logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")

    file_handler = RotatingFileHandler(
        cfg.log_file,
        maxBytes=5 * 1024 * 1024,  # 5 MB per file
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)

    root.addHandler(file_handler)
    root.addHandler(stream_handler)
    return root
