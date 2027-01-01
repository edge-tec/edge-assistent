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
from modules import gemini_limits

_lock = threading.Lock()
TTL = 60


def credentials(cfg):
    try:
        oauth = cfg.youtube_token_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        oauth = ""
    return {
        "gemini_ai": (cfg.gemini_api_key, cfg.gemini_model),
        "youtube_data": (cfg.youtube_api_key, cfg.youtube_channel_id),
        "youtube_oauth": (oauth, cfg.youtube_channel_id or "*"),
        "pixabay": (cfg.pixabay_api_key,),
        "pexels": (cfg.pexels_api_key,),
        "facebook_page": (cfg.fb_page_access_token, cfg.fb_page_id),
        "instagram": (cfg.fb_page_access_token, cfg.ig_business_account_id),
        "whatsapp": (cfg.whatsapp_access_token or cfg.fb_page_access_token, cfg.whatsapp_phone_number_id),
        "telegram": (cfg.telegram_bot_token, cfg.telegram_chat_id),
        "smtp_email": tuple(os.getenv("SMTP_"+k, "").strip() for k in ("HOST","USER","PASSWORD")),
    }


def _probe(name, values):
    key, target = values[0], values[-1]
    options = {"timeout": (3, 6), "allow_redirects": False}
    try:
        if name == "gemini_ai":
            gemini_limits.check(key, target)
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
        elif name == "pixabay":
            response = requests.get("https://pixabay.com/api/videos/", params={"key":key,"per_page":3}, **options)
        elif name == "pexels":
            response = requests.get("https://api.pexels.com/videos/popular", params={"per_page":1},
                                    headers={"Authorization":key}, **options)
        elif name == "telegram":
            response = requests.get(f"https://api.telegram.org/bot{key}/getChat", params={"chat_id":target}, **options)
        elif name in ("facebook_page","instagram","whatsapp"):
            response = requests.get("https://graph.facebook.com/v21.0/"+quote(target,safe=""),
                                    params={"fields":"id"}, headers={"Authorization":"Bearer "+key}, **options)
        else:
            return "unverified"

        if response.status_code == 429:
            if name == "gemini_ai":
                gemini_limits.note_limit(key, target, response, response.text)
            return "rate_limited"
        if response.status_code in (401, 403):
            return "access_denied"
        if response.status_code != 200:
            return "unverified"
        data = response.json()
        if not isinstance(data, dict) or "error" in data:
            return "access_denied" if isinstance(data, dict) and (data.get("error") or {}).get("code") in (401, 403, 190) else "unverified"
        if name == "gemini_ai":
            parts = data["candidates"][0]["content"]["parts"]
            ok = any(p.get("text","").strip() and not p.get("thought") for p in parts)
        elif name.startswith("youtube_"):
            ok = any(row.get("id") and target in ("*",row["id"]) for row in data["items"])
        elif name in ("pexels","pixabay"):
            ok = isinstance(data.get("videos" if name=="pexels" else "hits"),list)
        elif name == "telegram":
            ok = data.get("ok") is True and bool(data["result"]["id"])
        else:
            ok = data.get("id") == target
        return "connected" if ok else "unverified"
    except gemini_limits.RateLimited:
        return "rate_limited"
    except (requests.exceptions.JSONDecodeError, requests.Timeout, requests.RequestException, TypeError, KeyError, ValueError, IndexError, AttributeError):
        return "unverified"


def integration_status(cfg, live=False):
    values = credentials(cfg)
    fingerprint = hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()
    states = {k: "unverified" if all(v) else "missing" for k,v in values.items()}
    checked = None
    wait = gemini_limits.remaining(*values["gemini_ai"])
    with _lock:
        if live:
            cfg.db_path.parent.mkdir(parents=True,exist_ok=True)
        if live or cfg.db_path.is_file():
            with sqlite3.connect(cfg.db_path) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='integration_checks'").fetchone():
                    row = db.execute("SELECT checked,states FROM integration_checks WHERE fingerprint=?",
                                     (fingerprint,)).fetchone()
                    if row and 0 <= time.time()-row[0] < TTL:
                        cached = json.loads(row[1])
                        if cached.get("gemini_ai") != "rate_limited" or wait:
                            checked, states = row[0], cached
                if live and checked is None:
                    names = [k for k,v in states.items() if v=="unverified" and k!="smtp_email"]
                    with ThreadPoolExecutor(max_workers=5) as pool:
                        states.update(zip(names, pool.map(lambda k: _probe(k,values[k]), names)))
                    checked = int(time.time())
                    db.execute("""CREATE TABLE IF NOT EXISTS integration_checks
                        (id INTEGER PRIMARY KEY, fingerprint TEXT, checked INTEGER, states TEXT)""")
                    db.execute("INSERT OR REPLACE INTO integration_checks VALUES (1,?,?,?)",
                               (fingerprint,checked,json.dumps(states)))
    wait = gemini_limits.remaining(*values["gemini_ai"])
    if wait:
        states["gemini_ai"] = "rate_limited"
    for group, members in {"stock_media":("pixabay","pexels"),"youtube":("youtube_data","youtube_oauth")}.items():
        results = [states[k] for k in members]
        states[group] = "connected" if "connected" in results else (
            "missing" if all(s=="missing" for s in results) else "unverified")
    details = {k:v=="connected" for k,v in states.items()}
    return {"mode":"dry_run" if cfg.dry_run else "live", "details":details, "states":states,
            "connected":[k for k,v in details.items() if v],
            "missing":[k for k,v in states.items() if v=="missing"],
            "checked_at":checked, "gemini_retry_seconds":wait}
