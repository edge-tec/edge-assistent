"""Explicit service checks. Persist only status, timestamp and a configuration fingerprint."""
import hashlib
import json
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import requests
from modules import gemini_limits, api_quota
from modules.pixabay import Pixabay, Unavailable

_lock = threading.Lock()
TTL = 60
# Dashboard and API share the same live observations, including optional sources.
SERVICES = {
    "gemini_ai": ("Gemini · text generation","Configured model → alternate models"),
    "grok_ai": ("xAI Grok · failover AI","Auto-switch on Gemini limit"),
    "groq_ai": ("Groq Free · failover AI","Ultra-fast free Llama 3.3 70B"),
    "openrouter_ai": ("OpenRouter Free · failover AI","Free open models"),
    "inhouse_ollama": ("In-House AI · Ollama (Zero Limit)","100% local private AI"),
    "youtube_data": ("YouTube Data · channel","Public channel lookup"),
    "youtube_oauth": ("YouTube OAuth · channel","Sign in again if expired"),
    "pixabay": ("Pixabay · video search","Backup keys → Pexels"),
    "pexels": ("Pexels · video list","Pixabay"),
    "facebook_page": ("Facebook · page","Page identity only"),
    "tolet24_api": ("ToLet24 · Edge API v1","searchListings · knowledge · areas"),
    "instagram": ("Instagram · account","Account identity only"),
    "whatsapp": ("WhatsApp · phone","Phone identity only"),
    "telegram": ("Telegram · chat","Chat lookup only"),
    "smtp_email": ("SMTP · configuration only","No email sent"),
    "unsplash": ("Unsplash · photo search","Wikimedia"),
    "wikimedia": ("Wikimedia · site info","Openverse"),
    "openverse": ("Openverse · image search","Wikimedia"),
    "freesound": ("Freesound · search","No download"),
    "voice_tts": ("Bangla voice · manual preview","Cloned voice → Bangla Neural"),
}
DETAIL = {
    "dns_error":"DNS থেকে সার্ভারের ঠিকানা পাওয়া যায়নি",
    "tls_error":"TLS সার্টিফিকেট যাচাই ব্যর্থ",
    "proxy_error":"প্রক্সিতে সংযোগ ব্যর্থ",
    "websocket_error":"ভয়েস সার্ভার WebSocket সংযোগ গ্রহণ করেনি",
    "disconnected":"সংযোগ বিচ্ছিন্ন হয়েছে",
    "connected":"লাইভ যাচাই সফল", "missing":"সেটিংস অসম্পূর্ণ বা বন্ধ",
    "quota_limited":"অ্যাপের অনুরোধসীমা পূর্ণ",
    "rate_limited":"সাময়িক সীমা বা কোটা পূর্ণ", "access_denied":"অনুমতি পাওয়া যায়নি",
    "unverified":"সাম্প্রতিক যাচাই নেই", "timeout":"নির্ধারিত সময়ে উত্তর আসেনি",
    "network_error":"সংযোগ পাওয়া যায়নি", "invalid_response":"উত্তর যাচাই করা যায়নি",
}



def credentials(cfg):
    try:
        oauth = cfg.youtube_token_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        oauth = ""
    return {
        "unsplash": (cfg.unsplash_access_key,),
        "wikimedia": (cfg.enable_wikimedia_commons,),
        "openverse": (cfg.enable_openverse,),
        "freesound": (cfg.freesound_api_key,),
        "voice_tts": (True,),
        "gemini_ai": (cfg.gemini_api_key, cfg.gemini_model),
        "grok_ai": (cfg.grok_api_key, cfg.grok_model),
        "groq_ai": (cfg.groq_api_key, cfg.groq_model),
        "openrouter_ai": (cfg.openrouter_api_key, cfg.openrouter_model),
        "inhouse_ollama": (cfg.inhouse_llm_url, cfg.inhouse_llm_model) if cfg.inhouse_llm_enabled else ("", ""),
        "youtube_data": (cfg.youtube_api_key, cfg.youtube_channel_id),
        "youtube_oauth": (oauth, cfg.youtube_channel_id or "*"),
        "pixabay": cfg.all_pixabay_keys() or ("",),
        "pexels": (cfg.pexels_api_key,),
        "facebook_page": (cfg.fb_page_access_token, cfg.fb_page_id),
        "tolet24_api": (cfg.tolet24_api_key, cfg.tolet24_api_base) if cfg.tolet24_fb_assistant else ("", ""),
        "instagram": (cfg.fb_page_access_token, cfg.ig_business_account_id),
        "whatsapp": (cfg.whatsapp_access_token or cfg.fb_page_access_token, cfg.whatsapp_phone_number_id),
        "telegram": (cfg.telegram_bot_token, cfg.telegram_chat_id),
        "smtp_email": tuple(os.getenv("SMTP_"+k, "").strip() for k in ("HOST","USER","PASSWORD")),
    }


def _identity(name,values):
    if name=="gemini_ai":
        return values
    return json.dumps(values,sort_keys=True),"diagnostic:"+name


def _probe(name, values, path=None):
    key, target = values[0], values[-1]
    options = {"timeout": (3, 6), "allow_redirects": False}
    try:
        if name == "gemini_ai":
            gemini_limits.admit(key, target, path)
            model = quote(target.removeprefix("models/"), safe="")
            response = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key},
                json={"contents":[{"parts":[{"text":"Reply OK"}]}],
                      "generationConfig":{"maxOutputTokens":64}}, **options)
        elif name.startswith("youtube_"):
            params = {"part":"id", "maxResults":1}
            if name == "youtube_oauth":
                token = json.loads(key).get("token")
                if not token:
                    return "access_denied"
                options["headers"] = {"Authorization": "Bearer "+token}
                params["mine"] = "true"
            else:
                params["id"] = target
                options["headers"] = {"x-goog-api-key": key}
            response = requests.get("https://www.googleapis.com/youtube/v3/channels", params=params, **options)
        elif name == "unsplash":
            response = requests.get("https://api.unsplash.com/search/photos",
                headers={"Authorization":"Client-ID "+key},params={"query":"nature","per_page":1},**options)
        elif name == "wikimedia":
            response = requests.get("https://commons.wikimedia.org/w/api.php",
                headers={"User-Agent":"EdgeAssistantPro/1.0 (https://assistent.edgetec.org)"},
                params={"action":"query","meta":"siteinfo","format":"json"},**options)
        elif name == "openverse":
            response = requests.get("https://api.openverse.org/v1/images/",
                params={"q":"nature","page_size":1},**options)
        elif name == "freesound":
            response = requests.get("https://freesound.org/apiv2/search/text/",
                headers={"Authorization":"Token "+key},params={"query":"ambient","page_size":1},**options)
        elif name == "pixabay":
            try:
                pool = Pixabay(values,path)
                pool.search("river",3,6)
                if pool.cached and not any(row["state"]=="connected" and time.time()-row["checked_at"]<TTL
                                           for row in pool.status()):
                    return "unverified"
                return "connected"
            except Unavailable as exc:
                return exc.state
        elif name == "pexels":
            response = requests.get("https://api.pexels.com/videos/popular", params={"per_page":1},
                                    headers={"Authorization":key}, **options)
        elif name == "telegram":
            response = requests.get(f"https://api.telegram.org/bot{key}/getChat", params={"chat_id":target}, **options)
        elif name == "grok_ai":
            response = requests.get("https://api.x.ai/v1/models", headers={"Authorization": "Bearer " + key}, **options)
        elif name == "groq_ai":
            response = requests.get("https://api.groq.com/openai/v1/models", headers={"Authorization": "Bearer " + key}, **options)
        elif name == "openrouter_ai":
            response = requests.get("https://openrouter.ai/api/v1/models", headers={"Authorization": "Bearer " + key}, **options)
        elif name == "inhouse_ollama":
            response = requests.get(f"{key.rstrip('/')}/models", **options)
        elif name == "tolet24_api":
            response = requests.get(
                f"{target.rstrip('/')}/api/v1/areas",
                headers={"X-API-Key": key, "Accept": "application/json"},
                **options,
            )
        elif name in ("facebook_page","instagram","whatsapp"):
            fields = "id,name" if name == "facebook_page" else ("id,username" if name == "instagram" else "id")
            response = requests.get("https://graph.facebook.com/v21.0/"+quote(target,safe=""),
                                    params={"fields":fields}, headers={"Authorization":"Bearer "+key}, **options)
        else:
            return "unverified"

        if response.status_code == 429:
            gemini_limits.note_limit(*_identity(name,values),response,response.text,path)
            if path:
                api_quota.route_event(path,"quota_429","Health check",name)
            return "rate_limited"
        if response.status_code in (401, 403):
            return "access_denied"
        if response.status_code != 200:
            return "unverified"
        data = response.json()
        if name in ("grok_ai", "groq_ai", "openrouter_ai", "inhouse_ollama"):
            if isinstance(data, dict) and isinstance(data.get("data"), list):
                return "connected"
            return "unverified"
        if name == "tolet24_api":
            if isinstance(data, list) or (isinstance(data, dict) and "error" not in data):
                return "connected"
            return "unverified"
        if not isinstance(data, dict) or "error" in data:
            return "access_denied" if isinstance(data, dict) and (data.get("error") or {}).get("code") in (401, 403, 190) else "unverified"
        if name == "gemini_ai":
            parts = data["candidates"][0]["content"]["parts"]
            ok = any(p.get("text","").strip() and not p.get("thought") for p in parts)
        elif name.startswith("youtube_"):
            ok = any(row.get("id") and target in ("*",row["id"]) for row in data["items"])
        elif name in ("unsplash","openverse","freesound"):
            ok = isinstance(data.get("results"),list)
        elif name=="wikimedia":
            ok = bool(data.get("query",{}).get("general"))
        elif name in ("pexels","pixabay"):
            ok = isinstance(data.get("videos" if name=="pexels" else "hits"),list)
        elif name == "telegram":
            ok = data.get("ok") is True and bool(data["result"]["id"])
        else:
            ok = data.get("id") == target
        return "connected" if ok else "unverified"
    except api_quota.BudgetExceeded:
        return "quota_limited"
    except api_quota.BudgetUnavailable:
        return "unverified"
    except gemini_limits.RateLimited:
        return "rate_limited"
    except requests.Timeout:
        return "timeout"
    except requests.exceptions.JSONDecodeError:
        return "invalid_response"
    except requests.RequestException:
        return "network_error"
    except (TypeError, KeyError, ValueError, IndexError, AttributeError):
        return "unverified"


def _probe_with_meta(name, values, path=None):
    """Run live probe and also capture safe display name (e.g. Facebook Page name) when available."""
    state = _probe(name, values, path)
    display_name = ""
    if state == "connected" and name == "facebook_page":
        try:
            key, target = values[0], values[-1]
            r = requests.get(
                "https://graph.facebook.com/v21.0/" + quote(target, safe=""),
                params={"fields": "id,name"},
                headers={"Authorization": "Bearer " + key},
                timeout=(3, 5),
                allow_redirects=False,
            )
            if r.status_code == 200:
                display_name = str((r.json() or {}).get("name") or "").strip()[:80]
        except Exception:
            display_name = ""
    return state, display_name


def integration_status(cfg, live=False):
    values = credentials(cfg)
    fingerprint = hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()
    states = {k: "unverified" if all(v) else "missing" for k,v in values.items()}
    checked = None
    timings = {}
    resolved_names = {}
    def waits():
        waits_by_service = {name:seconds for name,value in values.items() if all(value) and name!="pixabay"
                and (seconds:=gemini_limits.remaining(*_identity(name,value),path=cfg.db_path))}
        pixabay = Pixabay(values["pixabay"],cfg.db_path)
        if pixabay.keys and pixabay.path.exists():
            seconds = pixabay.rate_wait()
            if seconds:
                waits_by_service["pixabay"] = seconds
        return waits_by_service
    with _lock:
        paused=waits()
        ready=[]
        if live:
            cfg.db_path.parent.mkdir(parents=True,exist_ok=True)
        if live or cfg.db_path.is_file():
            with sqlite3.connect(cfg.db_path) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='integration_checks'").fetchone():
                    row = db.execute("SELECT checked,states FROM integration_checks WHERE fingerprint=?",
                                     (fingerprint,)).fetchone()
                    if row and 0 <= time.time()-row[0] < TTL:
                        try:
                            cached=json.loads(row[1])
                            if isinstance(cached,dict) and all(cached.get(k) in DETAIL for k in values):
                                states={k:cached[k] for k in values}
                                checked=row[0]
                                if isinstance(cached.get("_ms"),dict):
                                    timings={k:v for k,v in cached["_ms"].items() if type(v) is int and v>=0}
                                if isinstance(cached.get("_names"),dict):
                                    resolved_names={k:str(v) for k,v in cached["_names"].items() if v}
                                for k in states:
                                    if states[k] in ("rate_limited","quota_limited") and k not in paused:
                                        ready.append(k)
                                        states[k]="unverified"
                                        timings.pop(k,None)
                        except (ValueError,TypeError):
                            pass
                if live and (checked is None or ready):
                    names=[k for k,v in states.items() if v=="unverified" and k not in paused
                           and k not in ("smtp_email","voice_tts") and (checked is None or k in ready)]
                    def timed(k):
                        start = time.monotonic()
                        try:
                            state, dname = _probe_with_meta(k,values[k],cfg.db_path)
                        except Exception:
                            state, dname = "unverified", ""
                        return k,state,round((time.monotonic()-start)*1000),dname
                    with ThreadPoolExecutor(max_workers=5) as pool:
                        for key,state,ms,dname in pool.map(timed,names):
                            states[key], timings[key] = state,ms
                            if dname:
                                resolved_names[key] = dname
                    checked = checked if checked is not None else int(time.time())
                    for name in paused:
                        states[name]="rate_limited"
                    db.execute("""CREATE TABLE IF NOT EXISTS integration_checks
                        (id INTEGER PRIMARY KEY, fingerprint TEXT, checked INTEGER, states TEXT)""")
                    db.execute("INSERT OR REPLACE INTO integration_checks VALUES (1,?,?,?)",
                               (fingerprint,checked,json.dumps(dict(states,_ms=timings,_names=resolved_names))))
    paused=waits()
    for name in paused:
        states[name]="rate_limited"
    try:
        budget=api_quota.status(cfg.db_path)["retry_seconds"]
    except api_quota.BudgetUnavailable:
        budget=0
        if all(values["gemini_ai"]):
            states["gemini_ai"]="unverified"
    if budget and all(values["gemini_ai"]):
        states["gemini_ai"]="quota_limited"
    wait=max(budget,paused.get("gemini_ai",0))
    for group, members in {"stock_media":("pixabay","pexels"),"youtube":("youtube_data","youtube_oauth")}.items():
        results = [states[k] for k in members]
        states[group] = "connected" if "connected" in results else (
            "missing" if all(s=="missing" for s in results) else "unverified")
    details = {k:v=="connected" for k,v in states.items()}
    return {"mode":"dry_run" if cfg.dry_run else "live", "details":details, "states":states,
            "names":resolved_names,
            "connected":[k for k,v in details.items() if v],
            "missing":[k for k,v in states.items() if v=="missing"],
            "checked_at":checked, "latency_ms":timings, "gemini_retry_seconds":wait,"retry_seconds":paused,"budget_retry_seconds":budget}
