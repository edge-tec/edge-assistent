"""Integration Health Dashboard UI: One-Click Test All APIs, Live Indicators, Quota Monitor, YT Wizard & Bangla Voice Preview."""

from __future__ import annotations

from pathlib import Path
from datetime import datetime, timezone
from html import escape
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
    if st_key in ("unverified","timeout","network_error","dns_error","tls_error","proxy_error","invalid_response","websocket_error"):
        return "<span style='display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;font-size:0.75rem;font-weight:700;background:#FEF9C3;color:#A16207;'>🟡 Unverified</span>"
    if st_key in ("rate_limited", "quota_limited"):
        return "<span style='display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;font-size:0.75rem;font-weight:700;background:#FFEDD5;color:#C2410C;'>🟠 Rate Limited</span>"
    if st_key in ("access_denied", "error"):
        return "<span style='display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;font-size:0.75rem;font-weight:700;background:#FEE2E2;color:#B91C1C;'>🔴 Access Denied</span>"
    return "<span style='display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;font-size:0.75rem;font-weight:700;background:#F1F5F9;color:#475569;'>⚪ Missing</span>"


def _stock_status(pool):
    rows = pool.status()
    if not rows:
        st.info("Settings থেকে Pixabay API Key যোগ করুন।")
        return
    st.dataframe([{
        "Key": f"#{r['slot']}",
        "Last result": r["state"],
        "Remaining": r["remaining"],
        "Retry in (s)": r["retry_seconds"],
        "Last request (UTC)": datetime.fromtimestamp(r["checked_at"],timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                              if r["checked_at"] else "—"
    } for r in rows],hide_index=True,width="stretch")
    eligible = next((r for r in rows if not r["retry_seconds"]),None)
    if eligible:
        st.caption(f"Next eligible key #{eligible['slot']} · A cached result uses no key.")
    else:
        st.warning(f"সব কী অপেক্ষায় আছে। পরবর্তী সুযোগ {min(r['retry_seconds'] for r in rows)} সেকেন্ড পরে।")


def _media_checks(settings):
    from modules.pixabay import Pixabay, Unavailable
    from modules.bangla_studio import verify_neural
    from modules.media_connection import failure
    from modules.integration_status import DETAIL
    pool = Pixabay(settings.all_pixabay_keys(),settings.db_path)
    st.markdown("#### Pixabay & বাংলা Neural Voice")
    st.caption("কী পরিবর্তন করতে Settings → Visual Quality খুলুন। তালিকা প্রতি ৫ সেকেন্ডে আপডেট হয়।")
    if st.button("Check saved Pixabay keys",disabled=not pool.keys):
        with st.spinner("Pixabay পরীক্ষা চলছে…"):
            for index,key in enumerate(pool.keys,1):
                try:
                    probe = Pixabay((key,),settings.db_path)
                    probe.search("river",3,6)
                    if probe.cached:
                        st.caption(f"Key #{index} · Cached result")
                    else:
                        st.success(f"Key #{index} · Live request passed")
                except Unavailable as exc:
                    st.warning(f"Key #{index} · {DETAIL.get(exc.state,exc.state)}")
                    if exc.state in ("network_error","timeout","dns_error","tls_error","proxy_error"):
                        break
        st.caption("একই সফল সার্চের ফল ২৪ ঘণ্টা ক্যাশে থাকে। সর্বশেষ অনুরোধের সময় টেবিলে দেখুন।")
    if hasattr(st,"fragment"):
        st.fragment(run_every=5)(_stock_status)(pool)
    else:
        _stock_status(pool)
    voice = settings.tts_voice if settings.tts_voice.startswith("bn-") else "bn-BD-NabanitaNeural"
    if st.button(f"Test Bengali Neural Voice · {voice}"):
        try:
            with st.spinner("ভয়েস, অডিও ও শব্দের সময় যাচাই চলছে…"):
                data,seconds = verify_neural(voice)
        except Exception as exc:
            cause = DETAIL.get(failure(exc),type(exc.__cause__ or exc).__name__)
            st.error(f"বাংলা ভয়েস পরীক্ষা সফল হয়নি ({cause})। সংযোগ ও নির্বাচিত ভয়েস দেখুন।")
        else:
            st.success(f"ভয়েস ও শব্দের সময় যাচাই হয়েছে · {seconds} সেকেন্ড")
            st.audio(data,format="audio/mp3")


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
            "পরীক্ষায় সক্রিয় AI মডেলগুলোর কোটা বা খরচ লাগতে পারে। বাংলা অডিও ও SMTP লগইনও যাচাই হবে। লাইভ Connected/Disconnected ইন্ডিকেটর, কোটা ও এরর মনিটরিং, অটোমেটিক রিট্রাই/ফলব্যাক, YouTube OAuth উইজার্ড এবং বাংলা ভয়েস ক্লোন প্রিভিউ।"
        )
    summary = None
    with hdr2:
        if st.button("⚡ One-Click Test All APIs", type="primary", use_container_width=True, key="ih_test_all_btn"):
            with st.spinner("সংযোগ পরীক্ষা হচ্ছে…"):
                summary = engine.test_all_apis()
            st.success("✅ পরীক্ষা শেষ হয়েছে। প্রতিটি সেবার ফল নিচে দেখুন।")

    from modules.cloud_runtime import worker_health, worker_slots, memory_limit, probe_interval
    with st.expander("সার্ভার ও স্বয়ংক্রিয় API পরীক্ষা"):
        health = worker_health(settings.db_path)
        labels = {"worker":"ওয়ার্কার","scheduler":"শিডিউলার","database":"ডেটাবেস"}
        for col,(key,label) in zip(st.columns(3),labels.items()):
            col.metric(label,"সক্রিয়" if health[key] else "যাচাই প্রয়োজন")
        ram = memory_limit()
        if ram:
            st.caption(f"সার্ভারের RAM সীমা {ram/1024**3:.1f} GiB · প্রস্তাবিত ওয়ার্কার সংখ্যা {sum(worker_slots().values())}")
        st.caption("প্রতিবার পরীক্ষায় সক্রিয় AI মডেলের কোটা বা খরচ লাগতে পারে। ০ দিলে স্বয়ংক্রিয় পরীক্ষা বন্ধ থাকে।")
        with st.form("cloud_integrations_timer"):
            interval = st.number_input("পরীক্ষার বিরতি (মিনিট)",0,1440,probe_interval(),step=15)
            if st.form_submit_button("পরীক্ষার সময় সংরক্ষণ"):
                if 0 < interval < 15:
                    st.error("ন্যূনতম বিরতি ১৫ মিনিট।")
                else:
                    save_env_fn({"EDGE_PROBE_INTERVAL_MINUTES":str(interval)})
                    st.success("সেটিং সংরক্ষিত। চালু ওয়ার্কার এক মিনিটের মধ্যে সেটিং পড়বে।")
    _media_checks(settings)
    summary = summary or engine.get_saved_snapshots()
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
        if not summary.get("checked_at"):
            st.info("সাম্প্রতিক পরীক্ষা নেই। ফল দেখতে One-Click Test All APIs চাপুন।")
        else:
            st.caption("শেষ পরীক্ষার ফল · " + str(services[0].get("checked_at","")))
        cols = st.columns(2)
        for idx, svc in enumerate(services):
            with cols[idx % 2]:
                with st.container(border=True):
                    badge = _status_badge_html(svc["status"])
                    lat = f"{svc['latency_ms']} ms" if svc["latency_ms"] else "—"
                    st.markdown(
                        f"<div style='display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;'>"
                        f"<strong style='font-size:0.95rem;'>{escape(svc['label'])}</strong>"
                        f"{badge}"
                        f"</div>"
                        f"<div style='font-size:0.83rem;color:var(--text-soft);margin-bottom:4px;'>{escape(svc['detail'])}</div>"
                        f"<div style='font-size:0.75rem;color:var(--text-muted);'>⏱️ {lat} · 🔄 Fallback: <code>{escape(svc['fallback_chain'])}</code></div>",
                        unsafe_allow_html=True,
                    )

    # ------------------------------------------------------------------
    # 2. API Quota, Automatic Retry/Fallback & Error Monitoring
    # ------------------------------------------------------------------
    with sub_quota:
        st.markdown("#### গত ২৪ ঘণ্টার API কার্যক্রম")
        if telemetry.get("recent_failures"):
            st.caption("সাম্প্রতিক ব্যর্থ অনুরোধ")
            st.table([{"সময়": datetime.fromtimestamp(item["at"]).isoformat(timespec="seconds"),
                       "মডেল": item["model"], "কারণ": item["reason"]}
                      for item in telemetry["recent_failures"]])
        q1, q2, q3 = st.columns(3)
        q1.metric("429 Quota Events", telemetry["quota_429_count"])
        q2.metric("Auto-Fallbacks Triggered", telemetry["fallback_count"])
        q3.metric("Auto-Retries Logged", telemetry["retry_count"])

        with st.container(border=True):
            from modules.api_quota import configure
            st.markdown("#### Gemini অনুরোধসীমা")
            budget=telemetry["request_budget"]
            if budget is None:
                st.error("ডেটাবেস থেকে অনুরোধসীমা যাচাই করা যায়নি।")
            else:
                st.caption("এটি অ্যাপের নিজস্ব সীমা। Google অ্যাকাউন্টের অবশিষ্ট কোটা এখানে দেখা যায় না। ০ মানে ওই সীমা বন্ধ।")
                with st.form("local_gemini_budget"):
                    left,right=st.columns(2)
                    minute=left.number_input("প্রতি ৬০ সেকেন্ড",0,10000000,budget["minute_limit"],1)
                    day=right.number_input("প্রতি ২৪ ঘণ্টা",0,10000000,budget["day_limit"],1)
                    if st.form_submit_button("সীমা সেভ করুন"):
                        configure(settings.db_path,minute,day)
                        st.rerun()
                if budget["minute_limit"] or budget["day_limit"]:
                    st.caption(f"সীমা চালু থাকা অবস্থায় গত ৬০ সেকেন্ডে {budget['minute_used']}টি ও গত ২৪ ঘণ্টায় {budget['day_used']}টি অনুরোধ। ব্যর্থ চেষ্টা ও লাইভ পরীক্ষাও গণনা হয়।")
                if budget["retry_seconds"]:
                    st.warning(f"স্থানীয় সীমা পূর্ণ। পরবর্তী সুযোগ প্রায় {budget['retry_seconds']} সেকেন্ড পরে।")
            st.markdown("#### Gemini মডেল ব্যবহারের ক্রম")
            st.dataframe(telemetry["model_routes"],hide_index=True,width="stretch")
            st.caption("Eligible মানে চেষ্টা করা যাবে। সংযোগ যাচাই করতে Live API Status দেখুন।")
            if st.button("অবস্থা আপডেট করুন",key="quota_refresh"):
                st.rerun()

        ev_col, log_col = st.columns(2)
        with ev_col:
            st.markdown("#### 📋 সাম্প্রতিক Retry / Fallback / Quota ইভেন্ট")
            events = telemetry.get("recent_events") or []
            if events:
                for ev in events[:12]:
                    st.caption(f"• `[{ev['event_type'].upper()}]` **{ev['service']}** — {ev['detail']} *({ev['created_at']})*")
            else:
                st.caption("সাম্প্রতিক রিট্রাই ইভেন্ট নেই। SDK কলের ব্যর্থতার কারণ System & Jobs-এ দেখুন।")

        with log_col:
            st.markdown("#### 🚨 সাম্প্রতিক ত্রুটির ধরন")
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
        has_secret = yt_info["oauth_client"]["configured"]
        has_oauth = bool(yt_info.get("oauth_configured"))
        scopes = yt_info.get("scopes") or {}

        s1, s2, s3 = st.columns(3)
        s1.metric("Step 1 · OAuth JSON", "✅ Ready" if has_secret else "⏳ Pending")
        s2.metric("Step 2 · Google Sign-In", "Token saved" if has_oauth else "⏳ Pending")
        s3.metric(
            "Step 3 · Saved Scopes",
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
            st.session_state.pop("ih_last_voice_preview", None)
            try:
                with st.spinner("বাংলা ভয়েস প্রিভিউ তৈরি হচ্ছে..."):
                    st.session_state["ih_last_voice_preview"] = engine.preview_bangla_voice(
                        text=sample_text, voice_choice=sel_neural, cloned_profile_name=sel_clone, rate=sel_rate)
            except Exception:
                st.error("প্রিভিউ তৈরি হয়নি। ভয়েস প্রোফাইল, API কোটা ও নেটওয়ার্ক পরীক্ষা করুন।")

        if st.session_state.get("ih_last_voice_preview"):
            vp = st.session_state["ih_last_voice_preview"]
            ap = Path(vp["audio_path"])
            if ap.exists():
                fb_note = " (Auto-fallback ব্যবহৃত হয়েছে)" if vp.get("fallback_used") else ""
                if vp.get("fallback_used"):
                    st.warning("নির্বাচিত ক্লোন ব্যবহার করা যায়নি। নিচের অডিওটি বিকল্প কণ্ঠে তৈরি।")
                st.info(f"ইঞ্জিন: **{vp['engine_used']}**{fb_note} · সময়: `{vp['latency_ms']} ms`")
                st.audio(ap.read_bytes(), format=vp.get("mime", "audio/mpeg"))
                st.download_button(
                    "📥 প্রিভিউ অডিও ডাউনলোড",
                    data=ap.read_bytes(),
                    file_name=ap.name,
                    mime=vp.get("mime", "audio/mpeg"),
                    use_container_width=True,
                )
