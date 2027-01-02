"""Modern All-in-One YouTube Channel Connect Hub UI for Settings & Keys."""

from __future__ import annotations

import os
import time
import hashlib
from pathlib import Path
from typing import Callable

import streamlit as st

from config.settings import Settings
from modules.video_calendar import Calendar
from modules.youtube_connect import (
    DEFAULT_SECRETS_PATH,
    DEFAULT_TOKEN_PATH,
    build_web_oauth_url,
    default_web_redirect_uri,
    disconnect_default_youtube,
    inspect_youtube_connection,
    list_youtube_channels,
    read_oauth_client_summary,
    resolve_youtube_channel,
    save_oauth_client_credentials,
    set_default_youtube_channel,
)
from scripts.auth_youtube import authenticate_youtube

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _identity(settings):
    path = settings.youtube_token_file
    return (settings.youtube_channel_id, hashlib.sha256(settings.youtube_api_key.encode()).digest(),
            str(path), path.stat().st_mtime_ns if path.is_file() else None)


def _verify(settings):
    result = inspect_youtube_connection(settings, live_check=True)
    result["_expires"] = time.monotonic() + 60
    result["_identity"] = _identity(settings)
    return result


def render_youtube_connect_hub(
    settings: Settings,
    save_env_fn: Callable[[dict[str, str]], None],
) -> None:
    """Render all 6 YouTube connection options in a sleek dark-glass hub."""
    with st.container(border=True):
        st.markdown("#### :material/smart_display: YouTube Channel Connect Hub")
        st.caption(
            "হ্যান্ডেল/URL দিয়ে দ্রুত কানেক্ট, Client ID/Secret পেস্ট, ব্রাউজার Web OAuth (Local ও VPS), লাইভ চ্যানেল প্রিভিউ এবং মাল্টি-চ্যানেল ম্যানেজার।"
        )

        sub_quick, sub_oauth, sub_multi = st.tabs(
            [
                ":material/link: Quick Connect & Status",
                ":material/passkey: OAuth Setup (Web & Local)",
                ":material/subscriptions: Multi-Channel Manager",
            ]
        )

        # ------------------------------------------------------------------
        # SUB-TAB 1: Quick Connect (@handle / URL) + Live Status & Preview
        # ------------------------------------------------------------------
        with sub_quick:
            live_status = st.session_state.get("yt_hub_live_status")
            if (not live_status or live_status.get("_expires",0) <= time.monotonic()
                    or live_status.get("_identity") != _identity(settings)):
                live_status = inspect_youtube_connection(settings, live_check=False)

            oauth_ok = bool(live_status.get("oauth_connected"))
            ro_ok = bool(live_status.get("read_only_connected"))
            scopes = live_status.get("scopes") or {}
            ch = live_status.get("channel") or {}

            c_info, c_act = st.columns([2.4, 1.3], vertical_alignment="center")
            with c_info:
                if oauth_ok:
                    st.success(
                        f"**YouTube OAuth Connected** · Channel ID: `{live_status.get('channel_id') or 'Auto-detect on test'}`"
                    )
                    scope_tags = [
                        f"{'OK' if scopes.get(k) else 'Missing'} {lbl}"
                        for k, lbl in (("upload", "Upload"), ("analytics", "Analytics"), ("comments", "Comments"))
                    ]
                    st.caption("Permissions: " + " · ".join(scope_tags))
                elif ro_ok:
                    st.info(
                        f"**Read-Only Connected** · Channel ID: `{live_status.get('channel_id')}` (RSS/Public Stats সক্রিয়; ভিডিও আপলোডের জন্য OAuth Setup ট্যাব ব্যবহার করুন)"
                    )
                elif live_status.get("oauth_configured") or live_status.get("channel_id"):
                    st.info("YouTube সেটিংস পাওয়া গেছে। সংযোগ যাচাই করতে Test & Preview Channel চাপুন।")
                else:
                    st.warning("এখনো কোনো YouTube চ্যানেল কানেক্ট করা হয়নি। নিচে `@handle` বা URL দিন অথবা **OAuth Setup** ট্যাব থেকে গুগল সাইন-ইন করুন।")

                if live_status.get("error"):
                    st.error(live_status["error"])

            with c_act:
                if st.button("Test & Preview Channel", icon=":material/verified:", type="primary", width="stretch", key="yt_hub_test_btn"):
                    with st.spinner("YouTube চ্যানেল ও পারমিশন যাচাই হচ্ছে..."):
                        st.session_state["yt_hub_live_status"] = _verify(settings)
                    st.rerun()
                if settings.youtube_token_file.is_file():
                    st.caption("এই পরীক্ষায় Dry Run চালু থাকলেও একটি ৬ সেকেন্ডের প্রাইভেট ভিডিও আপলোড হবে। পরের ক্লিকে একই ভিডিও যাচাই হবে।")
                    if st.button("Private upload test",key="yt_private_probe",width="stretch"):
                        from modules.youtube_probe import private_upload_check
                        try:
                            probe = private_upload_check(settings)
                            if probe["verified"]:
                                st.success("YouTube ভিডিও প্রসেস করেছে। সঠিক চ্যানেল ও Private অবস্থা যাচাই হয়েছে।")
                                st.link_button("YouTube-এ দেখুন","https://youtu.be/"+probe["id"])
                            else:
                                st.info("আপলোড আইডি পাওয়া গেছে। প্রসেসিং শেষে আবার যাচাই করুন।")
                        except Exception as exc:
                            st.error(f"আপলোড যাচাই অসম্পূর্ণ ({type(exc).__name__})। চ্যানেল, OAuth ও YouTube Studio দেখুন।")
                    if st.button("Disconnect OAuth", icon=":material/link_off:", width="stretch", key="yt_hub_disconnect_btn"):
                        disconnect_default_youtube(settings)
                        st.session_state.pop("yt_hub_live_status", None)
                        st.success("Default YouTube OAuth ডিসকানেক্ট করা হয়েছে।")
                        st.rerun()

            if ch and ch.get("channel_id"):
                with st.container(border=True):
                    p1, p2 = st.columns([0.8, 3.2], vertical_alignment="center")
                    with p1:
                        if ch.get("avatar_url"):
                            st.image(ch["avatar_url"], width=86)
                    with p2:
                        st.markdown(f"**{ch.get('title') or ch['channel_id']}** `{ch.get('handle') or ''}`")
                        st.caption(f"Channel ID: `{ch['channel_id']}`")
                        m1, m2, m3 = st.columns(3)
                        m1.metric("Subscribers", f"{ch['subscribers']:,}" if ch.get("subscribers") is not None else "Public RSS")
                        m2.metric("Videos", f"{ch['video_count']:,}" if ch.get("video_count") is not None else str(len(ch.get("recent_videos") or [])))
                        m3.metric("Total Views", f"{ch['view_count']:,}" if ch.get("view_count") is not None else "—")
                    recent = ch.get("recent_videos") or []
                    if recent:
                        with st.expander("সর্বশেষ পাবলিক ভিডিও (YouTube RSS)", expanded=False):
                            for v in recent:
                                st.markdown(f"- [{v['title']}]({v['url']}) `{v['published']}`")

            st.divider()
            st.markdown("##### :material/search: Quick Connect — `@handle` বা Channel URL দিয়ে অটো Channel ID বের করুন (OAuth ছাড়াই)")
            q_col1, q_col2 = st.columns([2.6, 1.2], vertical_alignment="bottom")
            with q_col1:
                handle_input = st.text_input(
                    "YouTube @handle, Channel URL অথবা UC... ID",
                    value=settings.youtube_channel_id,
                    placeholder="যেমন: @yourchannel অথবা https://youtube.com/@yourchannel",
                    key="yt_hub_handle_input",
                )
            with q_col2:
                if st.button("Auto-Detect & Save", icon=":material/auto_fix_high:", type="primary", width="stretch", key="yt_hub_resolve_btn"):
                    if not handle_input.strip():
                        st.error("একটি YouTube @handle বা চ্যানেল URL লিখুন।")
                    else:
                        with st.spinner("YouTube চ্যানেল খোঁজা হচ্ছে..."):
                            try:
                                info = resolve_youtube_channel(handle_input.strip(), api_key=settings.youtube_api_key)
                                save_env_fn({"YOUTUBE_CHANNEL_ID": info["channel_id"]})
                                st.session_state.pop("yt_hub_live_status", None)
                                st.success(f"পাওয়া গেছে: **{info['title']}** (`{info['channel_id']}`) — সেভ করা হয়েছে!")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"চ্যানেল শনাক্ত করা যায়নি: {exc}")

        # ------------------------------------------------------------------
        # SUB-TAB 2: OAuth Setup (Direct Client ID/Secret + Web & Local Login)
        # ------------------------------------------------------------------
        with sub_oauth:
            sec_summary = read_oauth_client_summary(Path(settings.youtube_client_secrets_file))
            redirect_uri = default_web_redirect_uri(settings)

            if sec_summary["configured"]:
                st.success(
                    f"OAuth Client Configured (`{sec_summary['client_type']}` · `{sec_summary['client_id_preview']}`)"
                )
            else:
                st.info("YouTube-এ ভিডিও আপলোড, অ্যানালিটিক্স ও কমেন্ট অটো-রিপ্লাই চালু করতে নিচে Google OAuth Client ID ও Secret দিন।")

            st.caption("Google Cloud Console → Credentials → OAuth 2.0 Client ID (Web application)-এ এই Redirect URI-টি যোগ করুন:")
            st.code(redirect_uri, language="text")

            oc1, oc2 = st.columns(2, gap="large")
            with oc1:
                st.markdown("##### :material/key: Option A — সরাসরি Client ID ও Client Secret পেস্ট করুন")
                with st.form("yt_direct_oauth_creds", clear_on_submit=True):
                    p_cid = st.text_input("Google OAuth Client ID", placeholder="1234567890-xxxx.apps.googleusercontent.com")
                    p_csec = st.text_input("Google OAuth Client Secret", type="password", placeholder="GOCSPX-...")
                    if st.form_submit_button("Client Credentials সেভ করুন", icon=":material/save:", type="primary", width="stretch"):
                        try:
                            saved_p = save_oauth_client_credentials(p_cid, p_csec, redirect_uri=redirect_uri, dest_path=DEFAULT_SECRETS_PATH)
                            save_env_fn({"YOUTUBE_CLIENT_SECRETS_FILE": str(saved_p)})
                            st.success("OAuth Client Credentials নিরাপদে সেভ হয়েছে! এবার ডান পাশ থেকে Sign in করুন।")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

            with oc2:
                st.markdown("##### :material/login: Option B — Sign in with Google (YouTube)")
                st.caption("Web OAuth লোকাল PC, মোবাইল ও VPS সব জায়গাতেই কাজ করে এবং লগইন করলেই Channel ID অটো সেট হয়।")
                if st.button("Web OAuth Login লিংক তৈরি করুন (Local ও VPS)", icon=":material/public:", type="primary", width="stretch", key="yt_web_oauth_gen"):
                    try:
                        flow_info = build_web_oauth_url(settings, redirect_uri=redirect_uri, make_default=True)
                        st.session_state["yt_pending_web_oauth_url"] = flow_info["auth_url"]
                    except Exception as exc:
                        st.error(str(exc))

                pending_url = st.session_state.get("yt_pending_web_oauth_url")
                if pending_url:
                    st.link_button(
                        "Continue with Google (YouTube OAuth)",
                        url=pending_url,
                        icon=":material/open_in_new:",
                        type="primary",
                        width="stretch",
                    )

                if st.button("⚡ Test Connection (YouTube OAuth লাইভ যাচাই)", icon=":material/verified:", width="stretch", key="yt_oauth_test_conn"):
                    with st.spinner("YouTube OAuth কানেকশন ও চ্যানেল লাইভ যাচাই করা হচ্ছে..."):
                        try:
                            from config.settings import live_settings
                            from modules.integration_status import verify as _verify_integrations
                            fresh_cfg = live_settings()
                            live_st = _verify(fresh_cfg)
                            st.session_state["yt_hub_live_status"] = live_st
                            _verify_integrations(fresh_cfg, "youtube_oauth")
                            if live_st.get("oauth_connected"):
                                ch_title = live_st.get("channel_title") or live_st.get("oauth_channel_title") or "YouTube Channel"
                                ch_id = live_st.get("channel_id") or fresh_cfg.youtube_channel_id or ""
                                st.success(f"✅ YouTube OAuth কানেক্টেড ও সক্রিয়! চ্যানেল: **{ch_title}** (`{ch_id}`)")
                            else:
                                err_txt = live_st.get("error") or "টোকেন পাওয়া যায়নি—উপরে 'Continue with Google (YouTube OAuth)' চাপুন এবং Allow দিন।"
                                st.error(f"❌ YouTube OAuth এখনো কানেক্ট হয়নি: {err_txt}")
                        except Exception as exc:
                            st.error(f"❌ কানেকশন টেস্ট ব্যর্থ: {exc}")

                if st.button("Local Desktop 1-Click OAuth (শুধু লোকাল PC)", icon=":material/laptop_mac:", width="stretch", key="yt_local_oauth_btn"):
                    sec_file = Path(settings.youtube_client_secrets_file)
                    if not sec_file.is_file():
                        st.error("আগে বাম পাশে Client ID/Secret সেভ করুন অথবা `youtube_client_secrets.json` আপলোড করুন।")
                    else:
                        with st.spinner("ব্রাউজারে Google OAuth উইন্ডো খোলা হচ্ছে..."):
                            try:
                                tok = authenticate_youtube(
                                    client_secrets_file=sec_file,
                                    token_output_file=settings.youtube_token_file,
                                    expected_channel=settings.youtube_channel_id,
                                    open_browser=True,
                                )
                                save_env_fn({"YOUTUBE_TOKEN_FILE": str(tok)})
                                st.session_state["yt_hub_live_status"] = _verify(settings)
                                if not st.session_state["yt_hub_live_status"]["oauth_connected"]:
                                    st.error("YouTube যাচাই হয়নি।")
                                    return
                                st.success("YouTube কানেক্ট সম্পন্ন হয়েছে!")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"YouTube OAuth ব্যর্থ ({type(exc).__name__})। Desktop client ও চ্যানেল নির্বাচন পরীক্ষা করুন।")

        # ------------------------------------------------------------------
        # SUB-TAB 3: Multi-Channel Manager (Synced with Video Calendar)
        # ------------------------------------------------------------------
        with sub_multi:
            channels = list_youtube_channels(settings)
            if channels:
                st.markdown("##### :material/subscriptions: কানেক্টেড YouTube চ্যানেলসমূহ")
                for ch_row in channels:
                    mc1, mc2, mc3, mc4 = st.columns([2.2, 1.0, 1.0, 0.9], vertical_alignment="center")
                    with mc1:
                        badge = " · Default" if ch_row.get("is_default") else ""
                        state_txt = "Active" if ch_row.get("active") else "Disabled"
                        st.markdown(f"**{ch_row['label']}** `{ch_row['target']}`{badge} ({state_txt})")
                    with mc2:
                        if not ch_row.get("is_default") and ch_row["key"] != "default":
                            if st.button("Set Default", key=f"yt_def_{ch_row['key']}", icon=":material/star:", width="stretch"):
                                try:
                                    set_default_youtube_channel(settings, ch_row["key"])
                                    st.session_state.pop("yt_hub_live_status", None)
                                    st.success(f"**{ch_row['label']}** এখন ডিফল্ট চ্যানেল!")
                                    st.rerun()
                                except Exception as exc:
                                    st.error(str(exc))
                    with mc3:
                        if ch_row["key"] != "default":
                            act_lbl = "Disable" if ch_row.get("active") else "Enable"
                            if st.button(act_lbl, key=f"yt_tog_{ch_row['key']}", width="stretch"):
                                Calendar(settings).manage(ch_row["key"], "disable" if ch_row.get("active") else "enable")
                                st.rerun()
                    with mc4:
                        if ch_row["key"] != "default":
                            if st.button("Remove", key=f"yt_rem_{ch_row['key']}", icon=":material/delete:", width="stretch"):
                                try:
                                    Calendar(settings).manage(ch_row["key"], "remove")
                                    st.rerun()
                                except Exception as exc:
                                    st.error(str(exc))
            else:
                st.info("এখনো কোনো অতিরিক্ত YouTube চ্যানেল যোগ করা হয়নি।")

            st.divider()
            st.markdown("##### :material/add_circle: নতুন আরেকটি YouTube চ্যানেল যোগ করুন")
            mc_a, mc_b = st.columns(2, gap="large")
            with mc_a:
                extra_label = st.text_input("নতুন চ্যানেলের নাম (Label)", placeholder="যেমন: Second Shorts Channel", key="yt_extra_label")
                if st.button("Web OAuth দিয়ে নতুন চ্যানেল কানেক্ট করুন", icon=":material/add_link:", type="primary", width="stretch", key="yt_extra_oauth_btn"):
                    try:
                        flow_info = build_web_oauth_url(
                            settings,
                            redirect_uri=default_web_redirect_uri(settings),
                            label=extra_label.strip(),
                            make_default=False,
                        )
                        st.session_state["yt_extra_oauth_url"] = flow_info["auth_url"]
                    except Exception as exc:
                        st.error(str(exc))
                if st.session_state.get("yt_extra_oauth_url"):
                    st.link_button(
                        "Authorize Extra YouTube Channel",
                        url=st.session_state["yt_extra_oauth_url"],
                        icon=":material/open_in_new:",
                        type="primary",
                        width="stretch",
                    )
            with mc_b:
                with st.form("yt_extra_token_form", clear_on_submit=True):
                    t_label = st.text_input("চ্যানেলের নাম", placeholder="যেমন: Vlog Channel")
                    t_cid = st.text_input("Channel ID (UC...)", placeholder="UCxxxxxxxxxxxxxxxxxxxxxx")
                    t_file = st.file_uploader("Upload Authorized Token JSON", type=["json"])
                    if st.form_submit_button("টোকেন ফাইল দিয়ে চ্যানেল যোগ করুন", icon=":material/upload_file:", width="stretch"):
                        if not t_file:
                            st.error("একটি authorized YouTube token JSON ফাইল আপলোড করুন।")
                        else:
                            try:
                                Calendar(settings).add_account(
                                    "youtube",
                                    t_label,
                                    t_cid,
                                    t_file.getvalue().decode("utf-8"),
                                )
                                st.success(f"**{t_label}** মাল্টি-চ্যানেল লিস্টে যোগ হয়েছে!")
                                st.rerun()
                            except Exception as exc:
                                st.error(str(exc))
