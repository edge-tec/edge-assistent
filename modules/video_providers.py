"""Schema-validated video requests. Only configured text providers receive the brief."""
import json
import re
from contextvars import ContextVar

import requests

from modules import api_quota, gemini_limits
from modules.ai_failover import configured_failover_providers
from modules.gemini_client import GeminiBrain


class InterruptedRender(RuntimeError):
    """No upload started. The worker can resume from saved media."""

active_job = ContextVar("video_job", default=None)


class ProvidersWaiting(RuntimeError):
    def __init__(self, seconds=60):
        self.seconds = max(60, seconds)
        super().__init__("No video AI provider returned a usable response")


def event(provider, outcome):
    current = active_job.get()
    if current:
        ops, jid = current
        with ops.db() as db:
            db.execute("INSERT INTO task_events(job,kind,detail) VALUES(?, 'provider', ?)",
                       (jid, f"{provider} · {outcome}"))


def local_voice(text, dest):
    """Robotic espeak-ng is permanently disabled in production. Use HumanVoiceEngine neural providers."""
    import os
    import shutil
    import subprocess
    if os.getenv("EDGE_ALLOW_OFFLINE_TEST_ESPEAK", "").strip() != "1":
        from modules.voice_engine import VoiceStageBlockedError
        raise VoiceStageBlockedError(
            "Robotic espeak-ng voice generation is permanently disabled in production. "
            "Configure a verified neural voice provider (Azure Neural, ElevenLabs, OpenAI TTS, Gemini TTS, or Edge Neural)."
        )
    binary = shutil.which("espeak-ng")
    if not binary:
        raise ProvidersWaiting()
    language = "bn" if re.search(r"[\u0980-\u09ff]", text) else "en"
    subprocess.run([binary,"-v",language,"-s","145","-w",dest.name,"--stdin"],cwd=dest.parent,
                   input=text,text=True,timeout=90,check=True,capture_output=True)
    event("espeak-ng", "offline test voice")
    return dest


class VideoBrain:
    def __init__(self, cfg):
        self.cfg = cfg

    def generate_structured(self, prompt, schema, system_instruction=None, temperature=0.7,
                            max_retries=2, before_request=None):
        # A queued job has an immutable topic and one script/review per schema.
        current = active_job.get()
        key = schema.__name__
        if current and key in ("StudioScript","StudioReview","BengaliProof","GeneratedScript","TopicHuntReport"):
            ops, jid = current
            with ops.db() as db:
                cached = db.execute("SELECT payload FROM video_steps WHERE job=? AND step=?", (jid,key)).fetchone()
            if cached:
                try:
                    result = schema.model_validate_json(cached[0])
                except ValueError:
                    pass
                else:
                    event(key,"resumed")
                    return result
        else:
            current = None

        cfg = self.cfg
        alternatives = {spec.id:spec for spec in configured_failover_providers(cfg)}
        order = (["gemini"] if cfg.all_gemini_keys() else []) + list(alternatives)
        preferred = (cfg.ai_primary_provider or "gemini").strip().lower()
        order.sort(key=lambda name: name != preferred)
        wait = 60
        for name in order:
            if name == "gemini":
                brain = GeminiBrain(cfg.gemini_api_key,cfg.gemini_model,db_path=cfg.db_path,
                                    api_keys=cfg.all_gemini_keys())
                try:
                    result = brain.generate_structured(prompt,schema,system_instruction,temperature,
                        max_retries,before_request=before_request,switch_on_quota=bool(alternatives))
                except (api_quota.BudgetExceeded,api_quota.BudgetUnavailable):
                    raise
                except RuntimeError as exc:
                    from modules.operations import VideoReviewRequired
                    if isinstance(exc,VideoReviewRequired):
                        raise
                    reason = gemini_limits.category(exc)
                    if isinstance(exc,gemini_limits.RateLimited):
                        wait = max(wait,exc.seconds)
                    elif reason == "provider_error":
                        reason = next((s for s in ("http_402","http_403","http_401","connection","timeout")
                                       if s in str(exc)),reason)
                    event(name,reason)
                    continue
            else:
                if before_request:
                    before_request()
                spec = alternatives[name]
                if not spec.is_inhouse:
                    api_quota.status(cfg.db_path,reserve=True)
                try:
                    result = self._alternate(spec,prompt,schema,system_instruction,temperature)
                except (requests.RequestException, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
                    event(name,gemini_limits.category(exc) if isinstance(exc,requests.RequestException) else "invalid JSON")
                    continue
            if name != order[0]:
                api_quota.route_event(cfg.db_path,"fallback","Completed "+key,name)
            event(name, "completed "+key)
            if current:
                with ops.db() as db:
                    db.execute("INSERT OR REPLACE INTO video_steps VALUES(?,?,?)",(jid,key,result.model_dump_json()))
            return result
        event("AI","waiting for availability" if order else "no configured providers")
        raise ProvidersWaiting(wait)

    def _alternate(self,spec,prompt,schema,system,temperature):
        if not isinstance(prompt,str):
            raise ValueError("Only text video briefs are supported")
        instruction = (system or "") + "\nReturn one JSON object matching this schema. No commentary.\n"
        instruction += json.dumps(schema.model_json_schema(),ensure_ascii=False)
        response = requests.post(spec.base_url.rstrip("/")+"/chat/completions",
            headers={"Authorization":"Bearer "+spec.api_key},
            json={"model":spec.model,"temperature":temperature,"max_tokens":4096,
                  "messages":[{"role":"system","content":instruction},{"role":"user","content":prompt}]},
            timeout=(6,120 if spec.is_inhouse else 55),allow_redirects=False)
        response.raise_for_status()
        data = response.json()
        content = data["choices"][0]["message"]["content"].strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*|\s*```$","",content,flags=re.I)
        return schema.model_validate_json(content)
