"""Two independent WAV recorders for the Streamlit voice clone screens."""
import base64
import binascii
from io import BytesIO
from pathlib import Path
import wave

import streamlit as st

_widget = st.components.v2.component(
    "edge_voice_recorder",
    html="""
    <section>
      <select aria-label="Microphone"><option value="">Default microphone</option></select>
      <div class="row">
        <button type="button">● Record</button>
        <meter aria-label="Microphone level" min="0" max="1" value="0"></meter>
        <time>00:00</time>
      </div>
      <div role="status" aria-live="polite"></div>
    </section>
    """,
    css="""
    section{border:1px solid #93a6cc66;border-radius:14px;padding:12px;font:14px system-ui;color:var(--text-main,#162642)}
    select{width:100%;padding:8px;border-radius:8px;border:1px solid #93a6cc66;background:var(--paper,white);color:inherit;font:inherit}
    .row{display:flex;gap:12px;align-items:center;margin-top:12px}
    button{border:0;border-radius:10px;padding:11px 15px;background:#1556f6;color:white;cursor:pointer;font:600 14px system-ui}
    button[data-active=true]{background:#c62a43}
    meter{min-width:24px;flex:1;height:18px;accent-color:#059669}
    time{font-variant-numeric:tabular-nums;font-weight:600}
    [role=status]{margin-top:8px;line-height:1.6;overflow-wrap:anywhere}
    [role=status][data-error=true]{color:#c53749;background:#fff1f2;border-radius:8px;padding:8px}
    """,
    js=Path(__file__).with_name("clone_recorder.js").read_text(encoding="utf-8"),
)


def decode_recording(value, minimum, maximum):
    if not isinstance(value,str) or len(value)>2_100_000:
        raise ValueError("Invalid audio payload.")
    try:
        raw = base64.b64decode(value,validate=True)
        with wave.open(BytesIO(raw),"rb") as wav:
            frames=wav.getnframes()
            if (wav.getnchannels()!=1 or wav.getsampwidth()!=2 or wav.getframerate()!=24000
                or not minimum*24000 <= frames <= maximum*24000):
                raise ValueError("Invalid WAV format or duration.")
            pcm=wav.readframes(frames)
            if len(pcm)!=2*frames or not any(pcm):
                raise ValueError("Empty audio.")
    except (binascii.Error, EOFError, wave.Error) as exc:
        raise ValueError("Invalid WAV.") from exc
    return raw,frames/24000


def record_voice(key,consent=False):
    minimum,maximum=(5,20) if consent else (10,30)
    label="Consent" if consent else "Voice sample"
    version=st.session_state.get(key+"_version",0)
    result=_widget(key=f"{key}_{version}",data={"min":minimum,"max":maximum,"label":label},
                   default={"wav":""},on_wav_change=lambda:None)
    if not result.wav:
        return None
    try:
        raw,seconds=decode_recording(result.wav,minimum,maximum)
    except ValueError:
        st.error("অডিও ঠিকভাবে পাওয়া যায়নি। আবার রেকর্ড করুন।")
        return None
    st.caption(f"✓ {label} · {seconds:.1f}s · 24 kHz WAV")
    st.audio(raw,format="audio/wav")
    if st.button("Clear recording",key=key+"_clear",icon=":material/delete:"):
        st.session_state[key+"_version"]=version+1
        st.rerun()
    return BytesIO(raw)


def microphone_help():
    with st.expander("মাইক্রোফোন কাজ না করলে",icon=":material/mic_off:"):
        st.write("ব্রাউজারের Site settings → Microphone → Allow করুন। Mac-এ System Settings → Privacy & Security → Microphone থেকে যে অ্যাপে রেকর্ড করছেন সেটিকে অনুমতি দিন।")
        st.write("এই ব্রাউজারে মাইক না পেলে একই কম্পিউটারে Chrome বা Safari-তে নিচের ঠিকানা খুলুন। অন্য ডিভাইস থেকে রেকর্ড করতে HTTPS প্রয়োজন।")
        st.code((st.context.url or "http://127.0.0.1:8501/").split("?")[0]+"?page=clone",language=None)
        st.caption("রেকর্ড শেষ হলে প্লেব্যাক শুনুন। নতুন রেকর্ড সেভ হলে আগেরটি বদলে যাবে। একই সঙ্গে ফাইল আপলোড করলে আপলোড করা ফাইল ব্যবহৃত হবে।")

# Google Voice Replication, Bengali (bn-IN). The speaker must read this verbatim.
# https://ai.google.dev/gemini-api/docs/voice-replication#consent-phrases-by-language
CONSENT_STATEMENT_BN = (
    "আমি এই ভয়েসের মালিক এবং আমি একটি সিন্থেটিক ভয়েস মডেল তৈরি করতে "
    "এই ভয়েস ব্যবহার করে Google-এর সাথে সম্মতি দিচ্ছি।"
)

def voice_language():
    lang = st.radio("রেকর্ডিংয়ের ভাষা", ["বাংলা", "English"], horizontal=True, key="clone_language")
    st.caption("নিজের কণ্ঠে দুটি রেকর্ডিং দিন। Create & Save চাপলে কণ্ঠের মডেল তৈরি ও সংরক্ষণের জন্য দুটি অডিও Google-এ পাঠানো হবে।")
    return "bn" if lang == "বাংলা" else "en"


def reading_prompt(lang, consent=False):
    from src.voice_cloner import CONSENT_STATEMENT_EN
    if consent:
        st.caption("সম্মত হলে একই কণ্ঠে নিচের বাক্যটি হুবহু পড়ুন। শেষ হলে Stop চাপুন।")
        st.info(CONSENT_STATEMENT_BN if lang == "bn" else CONSENT_STATEMENT_EN)
    elif lang == "bn":
        st.caption("স্বাভাবিকভাবে বাংলায় কথা বলুন। চাইলে এই নমুনাটি পড়ুন।")
        st.info("আজ সকালে নদীর ধারে হাঁটতে গিয়ে দেখি, কুয়াশার ভেতর দিয়ে একটা নৌকা এগিয়ে আসছে। মাঝি হঠাৎ বৈঠা তুলে আকাশের দিকে তাকালেন। আমিও তাকালাম। দেখি, এক ঝাঁক সাদা বক উড়ে যাচ্ছে।")
    else:
        st.caption("Speak naturally in English for 10–30 seconds in a quiet room.")
