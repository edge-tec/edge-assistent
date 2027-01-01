"""Integration Health Dashboard UI: One-Click Test All APIs, Live Indicators, Quota Monitor, YT Wizard & Bangla Voice Preview."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import streamlit as st

from config.settings import Settings
from modules.integration_health import IntegrationHealthEngine
from modules.youtube_connect import inspect_youtube_connection
from src.voice_cloner import VoiceCloneManager
from ui.youtube_connect_ui import render_youtube_connect_hub


def _status_badge_html(status: str) -> str:
    st_key = (status or "").strip().lower()
    if st_key == "connected":
        return "<span style='display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;font-size:0.75rem;font-weight:700;background:#DCFCE7;color:#15803D;'>🟢 Connected</span>"
    if st_key == "unverified":
        return "<span style='display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;font-size:0.75rem;font-weight:700;background:#FEF9C3;color:#A16207;'>🟡 Unverified</span>"
    if st_key in ("rate_limited", "quota_limited"):
        return "<span style='display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;font-size:0.75rem;font-weight:700;background:#FFEDD5;color:#C2410C;'>🟠 Rate Limited</span>"
    if st_key in ("access_denied", "error"):
        return "<span style='display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;font-size:0.75rem;font-weight:700;background:#FEE2E2;color:#B91C1C;'>🔴 Access Denied</span>"
    return "<span style='display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;font-size:0.75rem;font-weight:700;background:#F1F5F9;color:#475569;'>⚪ Missing</span>"


def render_integration_health_dashboard(
    settings: Settings,
    save_env_fn: Callable[[dict[str, str]], None],
) -> None:
    """Render the complete Integration Health Dashboard."""
    engine = IntegrationHealthEngine(settings=settings)

    hdr1, hdr2 = st.columns([2.6, 1.2], vertical_alignment="center")
    with hdr1:
        st.subheader("🛡️ Integration Health Dashboard")
        st.caption(
            "এক ক্লিকে সব API টেস্ট, লাইভ Connected/Disconnected ইন্ডিকেটর, কোটা ও এরর মনিটরিং, অটোমেটিক রিট্রাই/ফলব্যাক, YouTube OAuth উইজার্ড এবং বাংলা ভয়েস ক্লোন প্রিভিউ।"
        )
    with hdr2:
        if st.button("⚡ One-Click Test All APIs", type="primary", use_container_width=True, key="ih_test_all_btn"):
            with st.spinner("সব ১০টি API লাইভ টেস্ট করা হচ্ছে..."):
                st.session_state["ih_summary"] = engine.test_all_apis()
            st.success("✅ সব API-এর লাইভ স্ট্যাটাস আপডেট হয়েছে!")

    summary = st.session_state.get("ih_summary") or engine.get_saved_snapshots()
    telemetry = engine.get_quota_and_error_report()

    # KPI Row (Exact 5-Tier Status Counts)
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("🟢 Connected", f"{summary['connected']}/{summary['total']}")
    m2.metric("🟡 Unverified", summary.get("unverified", 0))
    m3.metric("🟠 Rate Limited", summary.get("rate_limited", 0))
    m4.metric("🔴 Access Denied", summary.get("access_denied", 0))
    m5.metric("⚪ Missing", summary.get("missing", 0))

    st.markdown(
        "<div style='display:flex;flex-wrap:wrap;gap:10px;padding:10px 14px;border-radius:12px;border:1px solid var(--border);background:var(--bg-card-soft);font-size:0.80rem;margin-bottom:10px;'>"
        "<span><strong>🟢 Connected</strong> — লাইভ যাচাই সফল</span>"
        "<span>·</span>"
        "<span><strong>🟡 Unverified</strong> — সেটিংস আছে, যাচাই হয়নি</span>"
        "<span>·</span>"
        "<span><strong>🟠 Rate Limited</strong> — অনুরোধের সীমা পূর্ণ</span>"
        "<span>·</span>"
        "<span><strong>🔴 Access Denied</strong> — অনুমতি পাওয়া যায়নি</span>"
        "<span>·</span>"
        "<span><strong>⚪ Missing</strong> — কনফিগারেশন অসম্পূর্ণ</span>"
        "</div>",
        unsafe_allow_html=True,
    )

    sub_live, sub_quota, sub_yt, sub_voice = st.tabs(
        [
            ":material/sensors: Live API Status",
            ":material/speed: Quota, Retry & Errors",
            ":material/passkey: YouTube OAuth Wizard",
            ":material/record_voice_over: বাংলা Voice Clone Preview",
        ]
    )

    # ------------------------------------------------------------------
    # 1. Live Connected / Disconnected Indicator Grid
    # ------------------------------------------------------------------
    with sub_live:
        services = summary.get("services") or []
        cols = st.columns(2)
        for idx, svc in enumerate(services):
            with cols[idx % 2]:
                with st.container(border=True):
                    badge = _status_badge_html(svc["status"])
                    lat = f"{svc['latency_ms']} ms" if svc["latency_ms"] else "—"
                    st.markdown(
                        f"<div style='display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;'>"
                        f"<strong style='font-size:0.95rem;'>{svc['label']}</strong>"
                        f"{badge}"
                        f"</div>"
                        f"<div style='font-size:0.83rem;color:var(--text-soft);margin-bottom:4px;'>{svc['detail']}</div>"
                        f"<div style='font-size:0.75rem;color:var(--text-muted);'>⏱️ {lat} · 🔄 Fallback: <code>{svc['fallback_chain']}</code></div>",
                        unsafe_allow_html=True,
                    )

    # ------------------------------------------------------------------
    # 2. API Quota, Automatic Retry/Fallback & Error Monitoring
    # ------------------------------------------------------------------
    with sub_quota:
        q1, q2, q3 = st.columns(3)
        q1.metric("429 Quota Events", telemetry["quota_429_count"])
        q2.metric("Auto-Fallbacks Triggered", telemetry["fallback_count"])
        q3.metric("Auto-Retries Logged", telemetry["retry_count"])

        with st.container(border=True):
            st.markdown("#### 🔄 সক্রিয় Automatic Retry ও Fallback চেইন")
            st.markdown(
                "- **AI Brain:** `gemini-3.5-flash-lite` → `gemini-2.5-flash` → `gemini-3.8-flash` → `gemini-3.6-flash` (404/429 হলে অটো সুইচ)\n"
                "- **Stock Footage:** `Pixabay Video API` → `Pexels API` → `AI Visuals + Ken Burns Motion`\n"
                "- **Bangla Voiceover:** `Cloned Voice` → `Gemini Studio TTS` → `Edge Bangla Neural (bn-BD-NabanitaNeural / PradeepNeural)`\n"
                "- **YouTube Trends:** `YouTube Data API v3` → `Official YouTube Atom RSS Feed`"
            )

        ev_col, log_col = st.columns(2)
        with ev_col:
            st.markdown("#### 📋 সাম্প্রতিক Retry / Fallback / Quota ইভেন্ট")
            events = telemetry.get("recent_events") or []
            if events:
                for ev in events[:12]:
                    st.caption(f"• `[{ev['event_type'].upper()}]` **{ev['service']}** — {ev['detail']} *({ev['created_at']})*")
            else:
                st.success("কোনো API কোটা বা রিট্রাই সমস্যা নেই — সবকিছু স্মুথ চলছে!")

        with log_col:
            st.markdown("#### 🚨 সাম্প্রতিক সিস্টেম এরর (`logs/app.log`)")
            log_errs = telemetry.get("recent_log_errors") or []
            if log_errs:
                st.code("\n".join(log_errs[:10]), language="text")
            else:
                st.success("কোনো সাম্প্রতিক এরর লগ নেই।")

    # ------------------------------------------------------------------
    # 3. YouTube OAuth Connection Wizard (3-Step Visual Guide + Hub)
    # ------------------------------------------------------------------
    with sub_yt:
        yt_info = inspect_youtube_connection(settings, live_check=False)
        has_secret = settings.youtube_client_secrets_file.exists()
        has_oauth = bool(yt_info.get("oauth_connected"))
        scopes = yt_info.get("scopes") or {}

        s1, s2, s3 = st.columns(3)
        s1.metric("Step 1 · OAuth JSON", "✅ Ready" if has_secret else "⏳ Pending")
        s2.metric("Step 2 · Google Sign-In", "✅ Connected" if has_oauth else "⏳ Not Connected")
        s3.metric(
            "Step 3 · Active Scopes",
            f"{sum(1 for v in scopes.values() if v)}/3 OK" if scopes else ("3/3 OK" if has_oauth else "0/3"),
        )
        render_youtube_connect_hub(settings=settings, save_env_fn=save_env_fn)

    # ------------------------------------------------------------------
    # 4. বাংলা Voice Clone Test ও Preview
    # ------------------------------------------------------------------
    with sub_voice:
        st.markdown("#### 🎙️ বাংলা Voice Clone Test ও Live Preview")
        st.caption("আপনার সেভ করা Cloned Voice অথবা বাংলাদেশি বাংলা Neural ভয়েস দিয়ে সাথে সাথে অডিও প্রিভিউ টেস্ট করুন।")

        vm = VoiceCloneManager(settings.voices_dir)
        profiles = vm.list_profiles()
        prof_names = ["(None — Use Bangla Neural)"] + [p.name for p in profiles]

        vc1, vc2, vc3 = st.columns(3)
        with vc1:
            sel_clone = st.selectbox("Cloned Voice প্রোফাইল", prof_names, key="ih_clone_select")
        with vc2:
            sel_neural = st.selectbox(
                "Bangla Neural Voice (Fallback / Primary)",
                ["bn-BD-NabanitaNeural", "bn-BD-PradeepNeural"],
                key="ih_neural_select",
            )
        with vc3:
            sel_rate = st.selectbox("স্পিচ স্পিড", ["+0%", "+4%", "+10%"], index=1, key="ih_rate_select")

        sample_text = st.text_area(
            "বাংলা টেস্ট টেক্সট লিখুন",
            value="আসসালামু আলাইকুম বস! আমি এজ অ্যাসিস্ট্যান্ট প্রো। আপনার ফটো স্টুডিও এবং ইউটিউব চ্যানেলের অটোমেশন সিস্টেম পুরোপুরি প্রস্তুত আছে।",
            height=90,
            key="ih_voice_text",
        )

        if st.button("🎙️ বাংলা ভয়েস প্রিভিউ শুনুন", type="primary", use_container_width=True, key="ih_voice_preview_btn"):
            with st.spinner("বাংলা ভয়েস প্রিভিউ তৈরি হচ্ছে..."):
                res = engine.preview_bangla_voice(
                    text=sample_text,
                    voice_choice=sel_neural,
                    cloned_profile_name=sel_clone,
                    rate=sel_rate,
                )
            st.session_state["ih_last_voice_preview"] = res

        if st.session_state.get("ih_last_voice_preview"):
            vp = st.session_state["ih_last_voice_preview"]
            ap = Path(vp["audio_path"])
            if ap.exists():
                fb_note = " (Auto-fallback ব্যবহৃত হয়েছে)" if vp.get("fallback_used") else ""
                st.success(f"✅ ইঞ্জিন: **{vp['engine_used']}**{fb_note} · সময়: `{vp['latency_ms']} ms`")
                st.audio(ap.read_bytes(), format=vp.get("mime", "audio/mpeg"))
                st.download_button(
                    "📥 প্রিভিউ অডিও ডাউনলোড",
                    data=ap.read_bytes(),
                    file_name=ap.name,
                    mime=vp.get("mime", "audio/mpeg"),
                    use_container_width=True,
                )
