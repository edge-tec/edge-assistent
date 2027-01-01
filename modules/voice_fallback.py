"""Optional OpenAI-compatible fallback. No tools, snapshot or saved history."""
from urllib.parse import urlsplit
import logging
import requests

logger = logging.getLogger(__name__)


def alternate(cfg, text="", audio=None, mime="audio/webm"):
    url = cfg.voice_fallback_url.rstrip("/")
    if not url or not cfg.voice_fallback_model:
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in {"localhost","127.0.0.1","::1"}):
            return None
        if parts.username or parts.password or parts.query or parts.fragment:
            return None
        headers = {"Authorization":"Bearer "+cfg.voice_fallback_key} if cfg.voice_fallback_key else {}
        def post(path, **kwargs):
            response = requests.post(url+path,headers=headers,timeout=(4,20),allow_redirects=False,**kwargs)
            if response.status_code != 200:
                raise ValueError("Fallback rejected request")
            return response.json()
        if audio is not None:
            if not cfg.voice_fallback_stt:
                return None
            media = mime.split(";")[0]
            ext = {"audio/webm":"webm","audio/mp4":"m4a","audio/wav":"wav","audio/ogg":"ogg","audio/mpeg":"mp3"}.get(media)
            if not ext:
                return None
            text = post("/audio/transcriptions",files={"file":("speech."+ext,audio,media)},
                        data={"model":cfg.voice_fallback_stt,"language":"bn"})["text"].strip()
        if not text:
            return None
        result = post("/chat/completions",json={"model":cfg.voice_fallback_model,"messages":[
            {"role":"system","content":"Answer briefly in Bangla. You cannot access private records, perform actions or claim you have completed them."},
            {"role":"user","content":text}]})
        reply = result["choices"][0]["message"]["content"].strip()
        if reply:
            return text,reply[:3000]
    except (requests.RequestException, ValueError, KeyError, TypeError, IndexError, AttributeError):
        logger.warning("Voice fallback unavailable")
    return None
