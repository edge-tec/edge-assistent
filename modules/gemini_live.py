"""Real-time Gemini Live 1 (Live Interactions v1beta) WebSocket bridge for human-like Bangla voice calls."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import inspect
import json
import logging
import typing
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from google import genai

from config.settings import Settings
from modules import access, owner_voice, gemini_limits, api_quota
from modules.operations import Ops
from modules.bangla_dialogue import memory_turn
from modules.voice_agent import BanglaVoiceAgent
from modules.voice_tools import VoiceToolRegistry

logger = logging.getLogger("modules.gemini_live")

LIVE_MODEL = "gemini-live-1"
DEFAULT_LIVE_VOICE = "Fola"
VALID_LIVE_VOICES = frozenset({"Fola", "Aoede", "Charon", "Kore", "Puck", "Fenrir", "Leda", "Zephyr"})

LIVE_CALL_ADDENDUM = (
    "\n\nREAL-TIME VOICE CALL MODE:\n"
    "- You are on a live, real-time phone-like voice call in Bangladeshi Bangla. Follow the selected form of address.\n"
    "- STRICT OBEDIENCE: Answer the Boss's exact question directly — never evade, never change topic, never act against their instruction.\n"
    "- Whenever asked about ToLet24 listings/updates, ALWAYS call `get_tolet24_live_summary` or `search_tolet24_listings` first and speak only exact verified facts from the tool result.\n"
    "- Whenever asked about Facebook Page posts, comments, or Messenger DMs, ALWAYS call the corresponding `read_facebook_*` or `reply_to_facebook_*` tool first.\n"
    "- Keep each spoken reply natural, warm, crisp, and conversational (typically 1–3 spoken sentences unless detailed advice is requested).\n"
    "- When calling a tool, you may briefly say one natural phrase (e.g., 'একটু দেখছি...') and then summarize the exact result clearly.\n"
    "- Never output markdown, asterisks, bullet symbols, or code syntax."
)


def resolve_live_voice(voice_hint: str | None) -> str:
    """Map UI voice selector values cleanly to supported gemini-live-1 preset voices."""
    raw = (voice_hint or "").strip()
    if raw.startswith("gemini:"):
        candidate = raw.split(":", 1)[1].strip()
        if candidate in VALID_LIVE_VOICES:
            return candidate
    if raw in VALID_LIVE_VOICES:
        return raw
    if "Pradeep" in raw:
        return "Charon"
    return DEFAULT_LIVE_VOICE


def _python_type_to_json_schema(annotation: Any) -> str:
    if annotation in (int,):
        return "integer"
    if annotation in (float,):
        return "number"
    if annotation in (bool,):
        return "boolean"
    origin = typing.get_origin(annotation)
    if origin is typing.Union:
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        if args:
            return _python_type_to_json_schema(args[0])
    return "string"


def build_live_tool_declarations(tools_registry: VoiceToolRegistry) -> list[dict[str, Any]]:
    """Convert VoiceToolRegistry bound methods into Live Interactions v1beta function tool schemas."""
    declarations: list[dict[str, Any]] = []
    for fn in tools_registry.as_gemini_tools():
        sig = inspect.signature(fn)
        try:
            hints = typing.get_type_hints(fn)
        except Exception:
            hints = {}
        properties: dict[str, Any] = {}
        required: list[str] = []
        for param_name, param in sig.parameters.items():
            if param_name == "self":
                continue
            prop: dict[str, Any] = {"type": _python_type_to_json_schema(hints.get(param_name, str))}
            if param.default is inspect.Parameter.empty:
                required.append(param_name)
            properties[param_name] = prop
        doc = " ".join((inspect.getdoc(fn) or fn.__name__).split())
        declarations.append(
            {
                "type": "function",
                "name": fn.__name__,
                "description": doc[:500],
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            }
        )
    return declarations


def execute_live_tool(
    tools_registry: VoiceToolRegistry,
    name: str,
    arguments: dict[str, Any] | None,
) -> tuple[Any, bool]:
    """Execute a registered VoiceToolRegistry function safely and return (result, is_error)."""
    tool_map = {fn.__name__: fn for fn in tools_registry.as_gemini_tools()}
    fn = tool_map.get(name)
    if not fn:
        return {"error": f"Unknown tool: {name}"}, True
    kwargs = arguments if isinstance(arguments, dict) else {}
    try:
        result = fn(**kwargs)
        return result, False
    except Exception as exc:
        logger.warning("Gemini Live tool '%s' failed: %s", name, exc)
        return {"error": str(exc)}, True


def verify_ws_auth(websocket: WebSocket) -> bool:
    """Authenticate WebSocket using the same policy as api/security.py (loopback skip or valid admin token)."""
    client_host = websocket.client.host if websocket.client else ""
    if access.local_request(client_host, websocket.headers):
        websocket.state.auto_tasks = access.desktop()
        return True
    auth_header = websocket.headers.get("authorization", "")
    token = auth_header[7:] if auth_header.startswith("Bearer ") else ""
    if not token:
        token = websocket.cookies.get("edge_session", "")
    if not token:
        protocols = websocket.scope.get("subprotocols", [])
        token = next((v.removeprefix("edge-auth.") for v in protocols if v.startswith("edge-auth.")), "")
    scope = access.session_scope(token)
    websocket.state.auto_tasks = scope == "password_session"
    if websocket.state.auto_tasks:
        websocket.state.login_token = token
    return scope in ("admin","password_session")


def _ev_get(ev: Any, key: str, default: Any = None) -> Any:
    if isinstance(ev, dict):
        return ev.get(key, default)
    return getattr(ev, key, default)


async def run_live_websocket(
    websocket: WebSocket,
    settings: Settings,
    voice: str = DEFAULT_LIVE_VOICE,
) -> None:
    """Bridge browser WebSocket audio/text/events <-> Gemini Live 1 (Live Interactions v1beta)."""
    if not verify_ws_auth(websocket):
        await websocket.close(code=4401, reason="Sign in required")
        return

    with access.admin_tasks(getattr(websocket.state, "auto_tasks", False)):
        await _run_authenticated_live(websocket, settings, voice)


async def _run_authenticated_live(websocket, settings, voice):
    await websocket.accept(subprotocol="edge-live" if "edge-live" in websocket.scope.get("subprotocols", []) else None)

    if owner_voice.guard_required(settings):
        await websocket.send_json({"type":"speaker_guard"})
        await websocket.close(code=1000)
        return

    from modules.ai_failover import configured_failover_providers
    has_failover = bool(configured_failover_providers(settings))
    live_gemini_key = settings.active_gemini_key(LIVE_MODEL) if hasattr(settings, "active_gemini_key") else settings.gemini_api_key.strip()

    if not live_gemini_key:
        if has_failover:
            await websocket.send_json({"type": "switch_to_handsfree", "reason": "GEMINI_API_KEY নেই — স্বয়ংক্রিয়ভাবে Hands-Free মোডে সুইচ হচ্ছে..."})
            await websocket.close(code=1000)
        else:
            await websocket.send_json({"type": "error", "message": "GEMINI_API_KEY কনফিগার করা নেই।"})
            await websocket.close(code=1011)
        return

    # If user selected a non-Gemini primary AI (Groq / In-House Ollama / Grok) or ALL Gemini keys are rate-limited, switch smoothly to Hands-Free Voice!
    primary = getattr(settings, "ai_primary_provider", "gemini") or "gemini"
    gem_wait = gemini_limits.remaining(live_gemini_key, LIVE_MODEL, path=settings.db_path)
    if has_failover and (primary != "gemini" or gem_wait > 0):
        reason = (
            f"Primary AI ({primary}) চালু আছে — স্বয়ংক্রিয়ভাবে Hands-Free ভয়েসে সুইচ হচ্ছে..."
            if primary != "gemini"
            else "Gemini-র কোটা শেষ — স্বয়ংক্রিয়ভাবে Groq / In-House AI Hands-Free ভয়েসে সুইচ হচ্ছে..."
        )
        await websocket.send_json({"type": "switch_to_handsfree", "reason": reason})
        await websocket.close(code=1000)
        return

    agent = BanglaVoiceAgent(settings=settings)
    resolved_voice = resolve_live_voice(voice)
    revision = agent.tools.state.preferences()["revision"]
    snapshot = agent._build_live_snapshot()
    recent = agent.tools.state.recall("", [])[-6:]
    hist_lines = []
    for turn in recent:
        if turn.get("user"):
            hist_lines.append(f"User: {turn['user']}")
        if turn.get("assistant"):
            hist_lines.append(f"Edge Assistant: {turn['assistant']}")
    hist_block = ("\nRecent conversation:\n" + "\n".join(hist_lines)) if hist_lines else ""
    system_instruction = f"{agent.system_prompt()}{LIVE_CALL_ADDENDUM}\n\n{snapshot}{hist_block}"
    tool_declarations = build_live_tool_declarations(agent.tools)

    client = genai.Client(api_key=live_gemini_key, http_options={"api_version": "v1beta","retry_options":{"attempts":1}})

    try:
        await asyncio.to_thread(gemini_limits.admit,live_gemini_key,LIVE_MODEL,settings.db_path)
        interaction = await asyncio.to_thread(
            client.interactions.create,
            model=LIVE_MODEL,
            store=False,
            system_instruction=system_instruction,
            tools=tool_declarations,
            generation_config={
                "thinking_level": "minimal",
                "speech_config": [{"voice": resolved_voice, "language": "bn-BD"}],
                "audio_config": {"input_stream": "audio/pcm;rate=16000", "vad_mode": "auto"},
            },
            api_version="v1beta",
        )
    except Exception as exc:
        if gemini_limits.category(exc)=="quota_429" and not isinstance(exc,gemini_limits.RateLimited):
            api_quota.route_event(settings.db_path,"quota_429","Live interaction")
            exc = gemini_limits.note_limit(live_gemini_key,LIVE_MODEL,getattr(exc,"response",None),getattr(exc,"details",None) or str(exc),settings.db_path)
        logger.warning("Failed to create Gemini Live 1 interaction: %s", gemini_limits.category(exc))
        message = "Gemini Live সংযোগ তৈরি করা যায়নি।"
        limited = isinstance(exc, (api_quota.BudgetExceeded, gemini_limits.RateLimited))
        cause = gemini_limits.category(exc)
        if has_failover and (limited or gemini_limits.transient(exc) or cause in
                             ("http_401", "http_402", "http_403", "http_404")):
            await websocket.send_json({
                "type": "switch_to_handsfree",
                "reason": f"Gemini Live ({cause}) পাওয়া যাচ্ছে না। বিকল্প AI দিয়ে Hands-Free মোড চালু হচ্ছে।",
            })
            await websocket.close(code=1000)
            return
        if limited:
            message = f"অনুরোধসীমা পূর্ণ। প্রায় {exc.seconds} সেকেন্ড পরে চেষ্টা করুন।"
        await websocket.send_json({"type":"error","message":message})
        await websocket.close(code=1011)
        return

    interaction_id = interaction.id
    transcript_sources: dict[str, str] = {}
    transcript_buffers: dict[str, str] = {}
    last_user_text = ""
    has_seen_audio_in_stream = False
    recorded_usage = False

    async def _safe_send_json(payload: dict[str, Any]) -> None:
        with contextlib.suppress(Exception):
            await websocket.send_json(payload)

    try:
        async with client.aio.interactions.connect(interaction_id, api_version="v1beta") as session:
            await _safe_send_json(
                {
                    "type": "ready",
                    "interaction_id": interaction_id,
                    "model": LIVE_MODEL,
                    "voice": resolved_voice,
                }
            )

            async def client_to_gemini() -> None:
                nonlocal last_user_text
                try:
                    while True:
                        message = await websocket.receive()
                        msg_type = message.get("type")
                        if msg_type == "websocket.disconnect":
                            return
                        if owner_voice.guard_required(settings):
                            await _safe_send_json({"type":"speaker_guard"})
                            await websocket.close(code=1000)
                            return
                        raw_bytes = message.get("bytes")
                        if raw_bytes:
                            await session.send(
                                {
                                    "event_type": "input.audio.append",
                                    "data": base64.b64encode(raw_bytes).decode("ascii"),
                                }
                            )
                            continue
                        raw_text = message.get("text")
                        if not raw_text:
                            continue
                        try:
                            payload = json.loads(raw_text)
                        except json.JSONDecodeError:
                            continue
                        kind = payload.get("type")
                        if kind == "text":
                            txt = str(payload.get("text") or "").strip()
                            if txt:
                                last_user_text = txt
                                mode = "immediate" if payload.get("immediate", True) else "queue"
                                await session.send(
                                    {
                                        "event_type": "input",
                                        "content": [{"type": "text", "text": txt}],
                                        "mode": mode,
                                    }
                                )
                        elif kind == "ping":
                            await _safe_send_json({"type": "pong"})
                        elif kind == "audio_stop":
                            await session.send({"event_type": "input.audio.stop"})
                        elif kind == "end":
                            with contextlib.suppress(Exception):
                                await session.complete()
                            return
                except WebSocketDisconnect:
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Live WS client_to_gemini stopped: %s", exc)

            async def gemini_to_client() -> None:
                nonlocal last_user_text, has_seen_audio_in_stream, recorded_usage
                try:
                    async for ev in session.receive():
                        et = _ev_get(ev, "event_type", "")

                        if et == "output.audio.start":
                            has_seen_audio_in_stream = False
                            await _safe_send_json({"type": "audio_start", "sample_rate": 24000})

                        elif et == "output.audio.append":
                            b64 = _ev_get(ev, "data")
                            if not b64:
                                continue
                            pcm = base64.b64decode(b64)
                            # Filter empty or <=4-byte all-zero leading PCM chunks (Best Practice #8)
                            if not has_seen_audio_in_stream and (len(pcm) <= 4 or not any(pcm)):
                                continue
                            has_seen_audio_in_stream = True
                            await websocket.send_bytes(pcm)

                        elif et == "output.audio.stop":
                            await _safe_send_json({"type": "audio_stop"})

                        elif et == "output.interrupted":
                            await _safe_send_json({"type": "interrupted"})

                        elif et == "output.transcript.start":
                            tid = str(_ev_get(ev, "transcript_id", "") or "")
                            src = str(_ev_get(ev, "source", "model") or "model")
                            if tid:
                                transcript_sources[tid] = src
                                transcript_buffers[tid] = ""

                        elif et == "output.transcript.delta":
                            tid = str(_ev_get(ev, "transcript_id", "") or "")
                            delta = str(_ev_get(ev, "text", "") or "")
                            src = transcript_sources.get(tid, str(_ev_get(ev, "source", "model") or "model"))
                            if tid and delta:
                                transcript_buffers[tid] = transcript_buffers.get(tid, "") + delta
                            if delta:
                                await _safe_send_json(
                                    {
                                        "type": "transcript",
                                        "source": src,
                                        "transcript_id": tid,
                                        "delta": delta,
                                        "full": transcript_buffers.get(tid, delta),
                                        "done": False,
                                    }
                                )

                        elif et == "output.transcript.stop":
                            tid = str(_ev_get(ev, "transcript_id", "") or "")
                            src = transcript_sources.get(tid, "model")
                            full = transcript_buffers.pop(tid, "").strip()
                            transcript_sources.pop(tid, None)
                            if full:
                                await _safe_send_json(
                                    {
                                        "type": "transcript",
                                        "source": src,
                                        "transcript_id": tid,
                                        "delta": "",
                                        "full": full,
                                        "done": True,
                                    }
                                )
                                if src == "user":
                                    last_user_text = full
                                elif src == "model":
                                    if memory_turn(agent.tools.triggered_actions):
                                        agent.tools.reset_turn_actions()
                                        last_user_text=""
                                        continue
                                    with contextlib.suppress(Exception):
                                        agent.tools.state.save_turn(
                                            last_user_text or "(লাইভ ভয়েস কল)",
                                            full,
                                            revision,
                                        )

                        elif et == "function_call":
                            token = getattr(websocket.state, "login_token", None)
                            if token and not await asyncio.to_thread(access.allowed, token, "password_session"):
                                await websocket.close(code=4401, reason="Sign in required")
                                return
                            call_id = str(_ev_get(ev, "call_id", "") or "")
                            name = str(_ev_get(ev, "name", "") or "")
                            raw_args = _ev_get(ev, "arguments") or {}
                            if isinstance(raw_args, str):
                                try:
                                    raw_args = json.loads(raw_args)
                                except json.JSONDecodeError:
                                    raw_args = {}
                            await _safe_send_json({"type": "tool_start", "name": name, "call_id": call_id})

                            async def _run_tool_async(cid: str = call_id, tname: str = name, targs: dict = raw_args) -> None:
                                try:
                                    result, is_error = await asyncio.wait_for(
                                        asyncio.to_thread(execute_live_tool, agent.tools, tname, targs),
                                        timeout=25.0,
                                    )
                                except asyncio.TimeoutError:
                                    result, is_error = {"error": f"Tool '{tname}' timed out after 25s"}, True
                                except Exception as exc:
                                    result, is_error = {"error": str(exc)[:180]}, True
                                with contextlib.suppress(Exception):
                                    await session.send(
                                        {
                                            "event_type": "function_result",
                                            "call_id": cid,
                                            "name": tname,
                                            "is_error": is_error,
                                            "result": result,
                                        }
                                    )
                                pending_approval = isinstance(result, dict) and result.get("status") == "awaiting_approval"
                                await _safe_send_json(
                                    {
                                        "type": "tool_done",
                                        "name": tname,
                                        "is_error": is_error,
                                        "pending_approval": pending_approval,
                                    }
                                )

                            asyncio.create_task(_run_tool_async())

                        elif et == "interaction.status_update":
                            status = str(_ev_get(ev, "status", "") or "")
                            usage = _ev_get(ev, "usage")
                            if usage and not recorded_usage and status in ("idle", "completed"):
                                incoming = getattr(usage, "total_input_tokens", None)
                                outgoing = getattr(usage, "total_output_tokens", None)
                                with contextlib.suppress(Exception):
                                    Ops(settings).record(LIVE_MODEL, "live_call", incoming, outgoing, False)
                                recorded_usage = True
                            await _safe_send_json({"type": "status", "status": status})

                        elif et == "interaction.requires_reconnection":
                            await _safe_send_json({"type": "reconnect_required"})
                            return

                        elif et == "error":
                            err = _ev_get(ev, "error")
                            msg = getattr(err, "message", None) or (err.get("message") if isinstance(err, dict) else str(err))
                            await _safe_send_json({"type": "error", "message": msg or "Live session error"})
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Live WS gemini_to_client stopped: %s", exc)
                    await _safe_send_json({"type": "error", "message": f"লাইভ কল বিচ্ছিন্ন হয়েছে ({type(exc).__name__})।"})

            t_in = asyncio.create_task(client_to_gemini())
            t_out = asyncio.create_task(gemini_to_client())
            done, pending = await asyncio.wait({t_in, t_out}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            for task in done:
                with contextlib.suppress(Exception):
                    task.result()
            with contextlib.suppress(Exception):
                await session.complete()
    except Exception as exc:
        logger.warning("Gemini Live session error: %s", exc)
        await _safe_send_json({"type": "error", "message": f"Gemini Live সংযোগ ব্যর্থ: {type(exc).__name__}"})
    finally:
        with contextlib.suppress(Exception):
            await websocket.close()
