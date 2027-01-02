"""Multi-Provider AI Failover & Zero-Rate-Limit In-House LLM Engine.

Supports OpenAI-compatible chat + full Function/Tool Calling across:
1. xAI Grok API (https://api.x.ai/v1)
2. Groq Free API (https://api.groq.com/openai/v1)
3. Cerebras Free API (https://api.cerebras.ai/v1)
4. OpenRouter Free API (https://openrouter.ai/api/v1)
5. Mistral Free API (https://api.mistral.ai/v1)
6. Hugging Face Free Inference API (https://router.huggingface.co/v1)
7. In-House Local AI via Ollama (http://127.0.0.1:11434/v1 — ZERO Rate Limit, 100% Private)
"""

from __future__ import annotations

import inspect
import json
import logging
import typing
from dataclasses import dataclass
from typing import Any, Callable

import requests

from config.settings import Settings
from modules import api_quota

logger = logging.getLogger("modules.ai_failover")

# Persistent HTTP Keep-Alive session (eliminates repeated TCP/TLS handshakes across all AI APIs)
_HTTP_SESSION = requests.Session()

# Cache resolved model IDs after 404 auto-discovery so we NEVER do extra /models round-trips!
_RESOLVED_MODELS: dict[str, str] = {}

_COMPACT_BANGLA_SYSTEM = (
    "You are Edge Assistant — the Boss's fast, sharp Bangladeshi Bangla AI executive partner. "
    "Address the user respectfully as 'বস' or 'স্যার' (never 'তুমি' or 'ভাই'). "
    "Reply in crisp, natural spoken Bangladeshi Bangla (2-4 short sentences, NO markdown/bullets/asterisks). "
    "STRICT RULES: Never evade or change topic; never invent facts, listings, numbers, or owner phone numbers. "
    "For ToLet24 listings/updates call get_tolet24_live_summary or search_tolet24_listings. "
    "For Facebook posts/comments/Messenger DMs call read_facebook_page_posts, read_facebook_post_comments, "
    "read_facebook_messenger_messages, reply_to_facebook_comment, or reply_to_facebook_messenger_dm. "
    "For connected sites call get_all_connected_sites_and_details."
)


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    base_url: str
    model: str
    api_key: str
    is_inhouse: bool = False


def _py_type_to_schema(ann: Any) -> str:
    if ann is int:
        return "integer"
    if ann is float:
        return "number"
    if ann is bool:
        return "boolean"
    origin = typing.get_origin(ann)
    if origin is typing.Union:
        args = [a for a in typing.get_args(ann) if a is not type(None)]
        if args:
            return _py_type_to_schema(args[0])
    return "string"


def build_openai_tool_schemas(tools: list[Callable[..., Any]]) -> tuple[list[dict[str, Any]], dict[str, Callable[..., Any]]]:
    """Convert Python tool methods into OpenAI-compatible function tool schemas."""
    schemas: list[dict[str, Any]] = []
    tool_map: dict[str, Callable[..., Any]] = {}
    for fn in tools:
        name = fn.__name__
        tool_map[name] = fn
        sig = inspect.signature(fn)
        try:
            hints = typing.get_type_hints(fn)
        except Exception:
            hints = {}
        props: dict[str, Any] = {}
        req: list[str] = []
        for pname, param in sig.parameters.items():
            if pname == "self":
                continue
            props[pname] = {"type": _py_type_to_schema(hints.get(pname, str))}
            if param.default is inspect.Parameter.empty:
                req.append(pname)
        doc = " ".join((inspect.getdoc(fn) or name).split())[:110]
        schemas.append({
            "type": "function",
            "function": {
                "name": name,
                "description": doc,
                "parameters": {
                    "type": "object",
                    "properties": props,
                    "required": req,
                },
            },
        })
    return schemas, tool_map


def configured_failover_providers(cfg: Settings) -> list[ProviderSpec]:
    """Return all configured failover providers in priority order (ends with Zero-Rate-Limit In-House Ollama)."""
    providers: list[ProviderSpec] = []
    if getattr(cfg, "openai_api_key", ""):
        providers.append(ProviderSpec("openai", "OpenAI", "https://api.openai.com/v1", cfg.openai_model or "gpt-4o-mini", cfg.openai_api_key))
    if getattr(cfg, "deepseek_api_key", ""):
        providers.append(ProviderSpec("deepseek", "DeepSeek", "https://api.deepseek.com/v1", cfg.deepseek_model or "deepseek-chat", cfg.deepseek_api_key))
    if cfg.grok_api_key:
        providers.append(ProviderSpec("grok", "xAI Grok", "https://api.x.ai/v1", cfg.grok_model or "grok-3-mini", cfg.grok_api_key))
    if cfg.groq_api_key:
        providers.append(ProviderSpec("groq", "Groq (Free)", "https://api.groq.com/openai/v1", cfg.groq_model or "llama-3.3-70b-versatile", cfg.groq_api_key))
    if cfg.cerebras_api_key:
        providers.append(ProviderSpec("cerebras", "Cerebras (Free)", "https://api.cerebras.ai/v1", cfg.cerebras_model or "llama-3.3-70b", cfg.cerebras_api_key))
    if cfg.openrouter_api_key:
        providers.append(ProviderSpec("openrouter", "OpenRouter (Free)", "https://openrouter.ai/api/v1", cfg.openrouter_model or "meta-llama/llama-3.3-70b-instruct:free", cfg.openrouter_api_key))
    if cfg.mistral_api_key:
        providers.append(ProviderSpec("mistral", "Mistral (Free)", "https://api.mistral.ai/v1", cfg.mistral_model or "mistral-small-latest", cfg.mistral_api_key))
    if cfg.hf_api_key:
        providers.append(ProviderSpec("huggingface", "Hugging Face (Free)", "https://router.huggingface.co/v1", cfg.hf_model or "Qwen/Qwen2.5-72B-Instruct", cfg.hf_api_key))
    if getattr(cfg, "custom_llm_url", "") and getattr(cfg, "custom_llm_model", ""):
        providers.append(ProviderSpec("custom", f"Custom AI ({cfg.custom_llm_model})", cfg.custom_llm_url.rstrip("/"), cfg.custom_llm_model, cfg.custom_llm_key or "none"))
    if cfg.inhouse_llm_enabled and cfg.inhouse_llm_url and cfg.inhouse_llm_model:
        providers.append(
            ProviderSpec(
                "inhouse_ollama",
                f"In-House AI ({cfg.inhouse_llm_model})",
                cfg.inhouse_llm_url.rstrip("/"),
                cfg.inhouse_llm_model,
                "ollama",
                is_inhouse=True,
            )
        )
    return providers


def _notify_telegram_switch(cfg: Settings, from_provider: str, to_provider: str, reason: str) -> None:
    """Send a brief non-blocking Telegram notice when AI automatically fails over."""
    if cfg.dry_run or not cfg.telegram_bot_token or not cfg.telegram_chat_id:
        return
    try:
        msg = (
            f"⚡ Edge Assistant AI Auto-Switch\n"
            f"• From: {from_provider}\n"
            f"• Active Now: {to_provider}\n"
            f"• Reason: {reason}"
        )
        requests.post(
            f"https://api.telegram.org/bot{cfg.telegram_bot_token}/sendMessage",
            json={"chat_id": cfg.telegram_chat_id, "text": msg},
            timeout=5,
        )
    except Exception:
        pass


def transcribe_with_groq_whisper(cfg: Settings, audio_bytes: bytes, mime_type: str = "audio/webm") -> str:
    """Fast, free Bangla/Banglish speech-to-text via Groq Whisper (whisper-large-v3-turbo) when Gemini is rate-limited."""
    if not cfg.groq_api_key or not audio_bytes:
        return ""
    media = (mime_type or "audio/webm").split(";")[0].strip().lower()
    ext = {
        "audio/webm": "webm",
        "audio/mp4": "m4a",
        "audio/wav": "wav",
        "audio/x-wav": "wav",
        "audio/ogg": "ogg",
        "audio/mpeg": "mp3",
    }.get(media, "webm")
    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {cfg.groq_api_key}"},
            files={"file": (f"voice.{ext}", audio_bytes, media)},
            data={"model": "whisper-large-v3-turbo", "language": "bn"},
            timeout=(5, 20),
        )
        if resp.status_code == 200:
            return str((resp.json() or {}).get("text") or "").strip()
    except Exception as exc:
        logger.warning("Groq Whisper STT failed: %s", exc)
    return ""


class MultiProviderFailoverEngine:
    """Executes chat + tool-calling across Grok, Free Open APIs, and In-House Ollama."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def run_chat_with_tools(
        self,
        user_text: str,
        system_instruction: str,
        tools: list[Callable[..., Any]] | None = None,
        history: list[dict[str, str]] | None = None,
        reason: str = "Gemini rate limit / unavailable",
        preferred_provider_id: str = "",
        notify_switch: bool = True,
    ) -> tuple[str, str] | None:
        """Try configured providers in order (with fast Keep-Alive HTTP + tool calling) and return (reply_text, provider_label)."""
        providers = configured_failover_providers(self.settings)
        if not providers:
            return None
        if preferred_provider_id:
            providers.sort(key=lambda p: 0 if p.id == preferred_provider_id else 1)

        tool_schemas, tool_map = build_openai_tool_schemas(tools or [])
        core_names = {
            "get_tolet24_live_summary", "search_tolet24_listings", "get_tolet24_site_knowledge",
            "get_all_connected_sites_and_details", "get_connected_facebook_page",
            "read_facebook_page_posts", "read_facebook_post_comments", "reply_to_facebook_comment",
            "read_facebook_messenger_messages", "reply_to_facebook_messenger_dm",
            "get_daily_summary", "search_live_web",
            "search_and_analyze_lifetime_memory", "remember_fact", "add_reminder", "list_upcoming_reminders",
        }
        selected_schemas = [s for s in tool_schemas if s["function"]["name"] in core_names] or tool_schemas[:12]

        # Keep this journal local to one turn. Record before invoking any tool:
        # an exception may occur after its external side effect has committed.
        journal = {}

        def guarded(name, fn):
            def invoke(**kwargs):
                key = (name, json.dumps(kwargs, sort_keys=True, ensure_ascii=False))
                if key not in journal:
                    journal[key] = {"error": "Unconfirmed action. Do not retry."}
                    journal[key] = fn(**kwargs)
                return journal[key]
            return invoke

        allowed = {s["function"]["name"] for s in selected_schemas}
        tool_map = {k: guarded(k, fn) for k, fn in tool_map.items() if k in allowed}
        for spec in providers:
            try:
                reply = self._call_provider(spec, system_instruction, user_text, selected_schemas, tool_map, history=history)
                if reply:
                    try:
                        api_quota.route_event(self.settings.db_path, "fallback", f"Switched to {spec.label} ({reason})", spec.id)
                    except Exception:
                        pass
                    if notify_switch:
                        _notify_telegram_switch(self.settings, "Gemini", spec.label, reason)
                        prefix = f"বস, Gemini-র রেট লিমিট বা সমস্যার কারণে আমি স্বয়ংক্রিয়ভাবে {spec.label}-এ সুইচ করেছি। "
                        return prefix + reply, spec.label
                    return reply, spec.label
            except Exception as exc:
                logger.warning("Failover provider %s failed: %s", spec.label, type(exc).__name__)
            if journal:
                # A non-empty result also stops the outer voice router switching to Gemini.
                return ("কাজের পর উত্তর পাওয়া যায়নি। আবার পাঠানোর আগে কাজের অবস্থা দেখুন।", spec.label)
        return None

    def _call_provider(
        self,
        spec: ProviderSpec,
        system_instruction: str,
        user_text: str,
        tool_schemas: list[dict[str, Any]],
        tool_map: dict[str, Callable[..., Any]],
        history: list[dict[str, str]] | None = None,
    ) -> str:
        url = f"{spec.base_url}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if spec.api_key:
            headers["Authorization"] = f"Bearer {spec.api_key}"
        if spec.id == "openrouter":
            headers["HTTP-Referer"] = self.settings.public_base_url or "https://assistent.edgetec.org"
            headers["X-Title"] = "Edge Assistant Pro"

        # Use compact system prompt to stay well under Groq/OpenRouter free TPM limits & maximize speed
        sys_text = _COMPACT_BANGLA_SYSTEM
        active_tools = tool_schemas
        if spec.is_inhouse and tool_schemas:
            inhouse_core = {
                "get_tolet24_live_summary", "search_tolet24_listings", "get_all_connected_sites_and_details",
                "get_connected_facebook_page", "read_facebook_page_posts", "read_facebook_post_comments",
                "read_facebook_messenger_messages", "get_daily_summary",
            }
            active_tools = [s for s in tool_schemas if s["function"]["name"] in inhouse_core] or tool_schemas[:8]

        messages: list[dict[str, Any]] = [{"role": "system", "content": sys_text}]
        for turn in (history or [])[-6:]:
            if turn.get("user"):
                messages.append({"role": "user", "content": str(turn["user"])[:500]})
            if turn.get("assistant"):
                messages.append({"role": "assistant", "content": str(turn["assistant"])[:500]})
        messages.append({"role": "user", "content": user_text})

        timeout = (5, 90) if spec.is_inhouse else (4, 14)
        def chat_request(payload):
            if not spec.is_inhouse:
                api_quota.status(self.settings.db_path,reserve=True)
            return _HTTP_SESSION.post(url, headers=headers, json=payload, timeout=timeout, allow_redirects=False)

        cache_k = f"{spec.base_url}|{spec.model}"
        active_model = _RESOLVED_MODELS.get(cache_k, spec.model)

        # Skip tool schemas on trivial 1-3 word greetings for <0.5s instant reply
        low_u = user_text.strip().lower()
        is_tiny_greeting = len(low_u) <= 22 and any(
            g in low_u for g in ("হ্যালো", "হাই", "সালাম", "কেমন", "ধন্যবাদ", "hello", "hi", "hey", "thanks", "ok", "ঠিক আছে")
        )
        if is_tiny_greeting:
            active_tools = []

        for hop in range(3):
            allow_tools = bool(active_tools) and hop < 2
            body: dict[str, Any] = {
                "model": active_model,
                "messages": messages,
                "temperature": 0.2,
                "max_tokens": 320 if spec.is_inhouse else 420,
            }
            if spec.is_inhouse:
                body["keep_alive"] = "30m"
                body["options"] = {"num_ctx": 4096}
            if allow_tools:
                body["tools"] = active_tools
                body["tool_choice"] = "auto"

            resp = chat_request(body)
            # If model ID returned 404 (deprecated/unavailable on account), auto-discover once and cache!
            if resp.status_code == 404 and hop == 0:
                try:
                    mr = _HTTP_SESSION.get(f"{spec.base_url}/models", headers=headers, timeout=6)
                    if mr.status_code == 200:
                        mids = [str(m.get("id") or "") for m in (mr.json().get("data") or []) if isinstance(m, dict)]
                        preferred = next(
                            (m for m in mids if any(k in m.lower() for k in ("llama-3.1-8b-instant", "llama-3.3", "llama-3.1", "qwen", "gemma", "gpt-oss"))
                             and not any(bad in m.lower() for bad in ("whisper", "guard", "tts", "embed", "vision"))),
                            next((m for m in mids if m and not any(bad in m.lower() for bad in ("whisper", "guard", "tts", "embed"))), ""),
                        )
                        if preferred and preferred != active_model:
                            active_model = preferred
                            _RESOLVED_MODELS[cache_k] = preferred
                            body["model"] = active_model
                            resp = chat_request(body)
                except Exception:
                    pass
            # If Groq hits 429 on 70b model, immediately retry on Groq's fast 8b bucket before giving up!
            if resp.status_code == 429 and spec.id == "groq" and "8b" not in active_model.lower():
                active_model = "llama-3.1-8b-instant"
                body["model"] = active_model
                resp = chat_request(body)
            # If a model rejects tool calling or payload size (400/413), retry cleanly without tools
            if resp.status_code in (400, 413) and "tools" in body:
                body.pop("tools", None)
                body.pop("tool_choice", None)
                resp = chat_request(body)
            resp.raise_for_status()
            data = resp.json()
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            tool_calls = msg.get("tool_calls") or []

            if tool_calls and tool_map and hop < 2:
                messages.append(msg)
                for tc in tool_calls[:3]:
                    fn_info = tc.get("function") or {}
                    fname = str(fn_info.get("name") or "")
                    raw_args = fn_info.get("arguments") or "{}"
                    try:
                        args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                    except (TypeError, ValueError):
                        args = None
                    fn = tool_map.get(fname) if isinstance(args, dict) else None
                    if fn:
                        try:
                            res = fn(**args)
                        except Exception as exc:
                            res = {"error": str(exc)[:160]}
                    else:
                        res = {"error": f"Unknown tool {fname}"}
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id") or f"call_{hop}_{fname}",
                        "name": fname,
                        "content": json.dumps(res, ensure_ascii=False, default=str)[:2600],
                    })
                if hop == 1:
                    messages.append({"role": "user", "content": "উপরের তথ্য থেকে এখন সরাসরি বাংলায় সংক্ষিপ্ত ও সঠিক উত্তর দিন।"})
                continue

            content = str(msg.get("content") or "").strip()
            if content:
                return content[:3500]
            # If model returned empty content with tools enabled, retry once cleanly without tools so reply is NEVER silent
            if allow_tools:
                active_tools = []
                continue
        return ""
