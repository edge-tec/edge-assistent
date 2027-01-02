"""Streamlit web interface for the Automated AI Video Pipeline."""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from src.ai_visuals import AIImageGenerator
from src.autopilot import AutonomousGrowthEngine, AutopilotSettings
from src.autopilot_store import AutopilotStore
from src.config import CONTENT_STYLES, EDGE_VOICES, GEMINI_TEXT_MODELS, GEMINI_VOICES, PipelineConfig
from src.models import PipelineResult, Scene, VideoFormat, VideoScript
from src.pipeline import VideoPipeline
from src.publisher import list_history_runs, send_to_telegram
from src.voice_cloner import VoiceCloneManager
from src.voiceover import VoiceoverGenerator

load_dotenv()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

st.set_page_config(
    page_title="Edge Assistant Pro · Video Pipeline",
    page_icon="🎬",
    layout="wide",
    initial_sidebar_state="collapsed",
)

from ui.login import require_admin
from ui.clone_recorder import record_voice, microphone_help, voice_language, reading_prompt
st.html(Path(__file__).parent / "ui" / "workspace.css")
require_admin()


st.html('<div class="edge-page"><strong>Video Pipeline</strong><span>Edge Assistant Pro</span></div>')
st.caption(
    "Gemini Flash scriptwriting + SEO Pack + Pixabay/Pexels/AI Ken Burns + Voice Cloning + MoviePy/FFmpeg assembly"
)

voice_manager = VoiceCloneManager(Path(os.getenv("VOICES_DIR", "voices")))
saved_clones = voice_manager.list_profiles()
default_clone = voice_manager.get_default_profile()

with st.sidebar:
    st.html('<div class="edge-brand"><i class="edge-mark"></i>Edge Assistant Pro</div>')
    st.subheader("Configuration")

    gemini_key = st.text_input(
        "Gemini API Key",
        value=os.getenv("GEMINI_API_KEY", ""),
        type="password",
        help="Used for Gemini script generation, SEO pack, AI images, Gemini TTS, and Voice Cloning.",
    )

    stock_provider = st.selectbox(
        "Stock Footage Provider",
        options=["pixabay", "pexels"],
        index=0,
        format_func=lambda p: "Pixabay (Instant Free API Key)" if p == "pixabay" else "Pexels",
    )

    stock_backups = ""
    if stock_provider == "pixabay":
        stock_backups = st.text_input("Pixabay backup keys (comma-separated)",type="password",
                                      value=os.getenv("PIXABAY_API_KEYS",""))
        stock_key = st.text_input(
            "Pixabay API Key",
            value=os.getenv("PIXABAY_API_KEY", ""),
            type="password",
            help="Get an instant free key at https://pixabay.com/api/docs/",
        )
    else:
        stock_key = st.text_input(
            "Pexels API Key",
            value=os.getenv("PEXELS_API_KEY", ""),
            type="password",
            help="Used to search and download free stock video clips from Pexels.",
        )

    st.divider()

    gemini_model = st.selectbox("Gemini Script Model", options=list(GEMINI_TEXT_MODELS), index=0)
    language = st.selectbox("Script & Voice Language", options=["Bangla", "English"], index=0)
    content_style = st.selectbox("Content Tone & Style", options=list(CONTENT_STYLES), index=0)

    format_label = st.radio(
        "Video Format",
        options=["Short Form (9:16 • 45–60s)", "Long Form (16:9 • 3–5m)"],
        index=0,
    )
    video_format = VideoFormat.SHORT if format_label.startswith("Short") else VideoFormat.LONG

    provider_options = ["cloned", "gemini", "edge"]
    default_provider_idx = 0 if saved_clones else 1
    voice_provider = st.selectbox(
        "Voiceover Engine",
        options=provider_options,
        index=default_provider_idx,
        format_func=lambda v: {
            "cloned": "My Cloned Voice (Saved Profile)",
            "gemini": "Gemini TTS (Studio Voices)",
            "edge": "Edge TTS (Free Neural Voices)",
        }[v],
    )

    selected_cloned_id = ""
    selected_voice = "Kore"

    if voice_provider == "cloned":
        if saved_clones:
            default_clone_idx = next(
                (i for i, p in enumerate(saved_clones) if default_clone and p.voice_id == default_clone.voice_id),
                0,
            )
            chosen_profile = st.selectbox(
                "Saved Cloned Voice",
                options=saved_clones,
                index=default_clone_idx,
                format_func=lambda p: f"{p.name} (Default)" if p.is_default else p.name,
            )
            selected_cloned_id = chosen_profile.voice_id
        else:
            st.info("No cloned voice saved yet. Open the **Voice Clone Studio** tab to add your voice.")
    elif voice_provider == "gemini":
        selected_voice = st.selectbox("Gemini Voice", options=list(GEMINI_VOICES), index=0)
    else:
        selected_voice = st.selectbox("Edge Neural Voice", options=list(EDGE_VOICES), index=0)

    voice_speed = st.slider(
        "Voice Speed",
        min_value=0.85,
        max_value=1.35,
        value=1.05 if video_format == VideoFormat.SHORT else 1.0,
        step=0.05,
        format="%.2fx",
        help="Slightly faster (1.05x–1.15x) works great for Shorts/Reels.",
    )

    burn_subtitles = st.checkbox("Burn synchronized subtitles into video", value=True)

    with st.expander("🎨 Visual & Editing Quality", expanded=False):
        subtitle_style = st.selectbox(
            "Subtitle Style",
            options=["viral", "classic"],
            index=0,
            format_func=lambda s: "Viral Word-by-Word (Reels/Hormozi)" if s == "viral" else "Classic Bottom SRT",
            disabled=not burn_subtitles,
        )
        subtitle_position = st.selectbox(
            "Subtitle Position",
            options=["bottom", "center"],
            index=0,
            disabled=not (burn_subtitles and subtitle_style == "viral"),
        )
        subtitle_highlight_color = st.selectbox(
            "Active Word Highlight Color",
            options=["yellow", "cyan", "green", "white"],
            index=0,
            disabled=not (burn_subtitles and subtitle_style == "viral"),
        )

        st.divider()
        ai_visuals_mode = st.selectbox(
            "AI Image + Ken Burns Motion",
            options=["fallback", "always", "off"],
            index=0,
            format_func=lambda m: {
                "fallback": "Fallback (when stock clip missing)",
                "always": "Always AI Images (Full Ken Burns)",
                "off": "Off (Stock footage only)",
            }[m],
        )
        enable_transitions = st.checkbox("Smooth scene transitions (fade)", value=True)

        st.divider()
        bgm_upload = st.file_uploader(
            "Background Music (BGM)",
            type=["mp3", "wav", "m4a", "ogg"],
            help="Optional royalty-free music mixed under voiceover.",
        )
        bgm_volume = st.slider("BGM Volume", min_value=0.05, max_value=0.60, value=0.22, step=0.02)
        bgm_ducking = st.checkbox("Auto-Ducking (lower BGM during speech)", value=True)

        st.divider()
        wm_upload = st.file_uploader(
            "Channel Logo / Watermark",
            type=["png", "jpg", "jpeg", "webp"],
            help="Optional transparent PNG logo overlaid on the video.",
        )
        wm_position = st.selectbox(
            "Watermark Position",
            options=["top-right", "top-left", "bottom-right", "bottom-left"],
            index=0,
        )
        wm_opacity = st.slider("Watermark Opacity", min_value=0.15, max_value=1.0, value=0.75, step=0.05)

    with st.expander("🚀 Auto-Publishing (Telegram / Webhook)", expanded=False):
        telegram_bot_token = st.text_input(
            "Telegram Bot Token",
            value=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            type="password",
            help="Create a bot via @BotFather on Telegram.",
        )
        telegram_chat_id = st.text_input(
            "Telegram Chat / Channel ID",
            value=os.getenv("TELEGRAM_CHAT_ID", ""),
            help="Your personal Telegram chat ID or @channel_username.",
        )
        auto_send_telegram = st.checkbox(
            "Auto-send finished videos to Telegram",
            value=os.getenv("AUTO_SEND_TELEGRAM", "false").lower() in ("1", "true", "yes"),
        )
        webhook_url = st.text_input(
            "Automation Webhook URL (Optional)",
            value=os.getenv("WEBHOOK_URL", ""),
            placeholder="https://hooks.zapier.com/... or n8n webhook URL",
            help="POSTs video metadata & SEO pack upon completion.",
        )

    keep_temp = st.checkbox("Keep temporary scene clips", value=False)
    output_dir = st.text_input("Output Directory", value=os.getenv("OUTPUT_DIR", "output"))


def _build_pipeline_config() -> PipelineConfig:
    assets_cache = Path(output_dir.strip() or "output") / "_ui_assets"
    assets_cache.mkdir(parents=True, exist_ok=True)

    bgm_path: Path | None = None
    if bgm_upload is not None:
        bgm_path = assets_cache / f"bgm{Path(bgm_upload.name).suffix or '.mp3'}"
        bgm_path.write_bytes(bgm_upload.getvalue())

    wm_path: Path | None = None
    if wm_upload is not None:
        wm_path = assets_cache / f"watermark{Path(wm_upload.name).suffix or '.png'}"
        wm_path.write_bytes(wm_upload.getvalue())

    return PipelineConfig(
        gemini_api_key=gemini_key.strip(),
        gemini_model=gemini_model,
        stock_provider=stock_provider,
        pixabay_api_keys=stock_backups.strip(),
        pixabay_api_key=stock_key.strip() if stock_provider == "pixabay" else "",
        pexels_api_key=stock_key.strip() if stock_provider == "pexels" else "",
        language=language,
        content_style=content_style,
        voice_speed=voice_speed,
        subtitle_font="Noto Sans Bengali" if language == "Bangla" else "Arial",
        subtitle_style=subtitle_style,
        subtitle_position=subtitle_position,
        subtitle_highlight_color=subtitle_highlight_color,
        ai_visuals_mode=ai_visuals_mode,
        enable_transitions=enable_transitions,
        bgm_path=bgm_path,
        bgm_volume=bgm_volume,
        bgm_ducking=bgm_ducking,
        watermark_path=wm_path,
        watermark_position=wm_position,
        watermark_opacity=wm_opacity,
        telegram_bot_token=telegram_bot_token.strip(),
        telegram_chat_id=telegram_chat_id.strip(),
        auto_send_telegram=auto_send_telegram,
        webhook_url=webhook_url.strip(),
        voice_provider=voice_provider,
        gemini_voice=selected_voice if voice_provider == "gemini" else "Kore",
        cloned_voice_id=selected_cloned_id if voice_provider == "cloned" else "",
        edge_voice=selected_voice if voice_provider == "edge" else "bn-BD-PradeepNeural",
        output_dir=Path(output_dir.strip() or "output"),
        burn_subtitles=burn_subtitles,
        keep_temp_files=keep_temp,
    )


def _run_render_with_progress(pipeline: VideoPipeline, script_or_topic: VideoScript | str) -> None:
    progress_bar = st.progress(0.0, text="Starting pipeline...")
    log_lines: list[str] = []

    with st.status("Running automated video pipeline...", expanded=True) as status_box:
        log_placeholder = st.empty()

        def on_progress(stage: str, pct: float, message: str) -> None:
            clamped = max(0.0, min(1.0, pct))
            progress_bar.progress(clamped, text=f"{int(clamped * 100)}% — {message}")
            log_lines.append(f"- **[{stage.upper()}]** {message}")
            log_placeholder.markdown("\n".join(log_lines))

        try:
            if isinstance(script_or_topic, VideoScript):
                result: PipelineResult = pipeline.run_from_script(
                    script=script_or_topic,
                    progress_cb=on_progress,
                )
            else:
                result = pipeline.run(
                    topic=script_or_topic,
                    video_format=video_format,
                    progress_cb=on_progress,
                )
            st.session_state["last_result"] = result
            st.session_state.pop("draft_script", None)
            st.session_state.pop("generated_thumbnail", None)
            status_box.update(label="Video generation complete!", state="complete", expanded=False)
        except Exception as exc:
            status_box.update(label="Pipeline failed", state="error", expanded=True)
            st.exception(exc)


tab_autopilot, tab_generate, tab_batch, tab_history, tab_clone = st.tabs(
    [
        "🤖 Autopilot Brain",
        "🎬 Generate Video",
        "📦 Batch Queue",
        "🗂️ Project History",
        "🎙️ Voice Clone Studio",
    ]
)

# ---------------------------------------------------------------------------
# TAB 0: Autonomous Viral Autopilot Control Center
# ---------------------------------------------------------------------------
with tab_autopilot:
    st.subheader("🤖 Autonomous Viral Growth & Self-Improving Autopilot")
    st.caption(
        "Daily viral trend hunting + YouTube/Facebook analytics audit + self-learning memory + "
        "real-time comment/message auto-responder + viewer suggestion miner."
    )

    ap_store = AutopilotStore()
    ap_mem = ap_store.load_memory()

    with st.expander("⚙️ Channel & Platform Credentials (YouTube + Facebook)", expanded=False):
        ap_c1, ap_c2 = st.columns(2)
        with ap_c1:
            ap_niche = st.text_input(
                "Channel / Page Niche",
                value=ap_mem.get("niche") or os.getenv("CHANNEL_NICHE", "Bangla Tech, AI & Documentary"),
            )
            ap_region = st.selectbox("Trend Region", options=["BD", "IN", "US", "GB"], index=0)
            yt_api_key = st.text_input(
                "YouTube Data API v3 Key",
                value=os.getenv("YOUTUBE_API_KEY", ""),
                type="password",
            )
            yt_channel_id = st.text_input(
                "YouTube Channel ID (UC...)",
                value=os.getenv("YOUTUBE_CHANNEL_ID", ""),
            )
        with ap_c2:
            fb_page_id = st.text_input(
                "Facebook Page ID",
                value=os.getenv("FB_PAGE_ID", ""),
            )
            fb_access_token = st.text_input(
                "Facebook Page Access Token",
                value=os.getenv("FB_PAGE_ACCESS_TOKEN", ""),
                type="password",
            )
            ap_live_reply = st.checkbox(
                "Enable LIVE auto-replies on Facebook comments & messages",
                value=os.getenv("AUTOPILOT_LIVE_REPLY", "true").lower() in ("1", "true", "yes"),
            )

    def _make_autopilot_engine() -> AutonomousGrowthEngine:
        return AutonomousGrowthEngine(
            pipeline_config=_build_pipeline_config(),
            settings=AutopilotSettings(
                niche=ap_niche.strip(),
                region=ap_region,
                youtube_api_key=yt_api_key.strip(),
                youtube_channel_id=yt_channel_id.strip(),
                fb_page_id=fb_page_id.strip(),
                fb_access_token=fb_access_token.strip(),
                live_reply=ap_live_reply,
            ),
        )

    ap_b1, ap_b2, ap_b3, ap_b4 = st.columns(4)
    with ap_b1:
        run_full_ap = st.button("⚡ Run Full Daily Autopilot", type="primary", width="stretch")
    with ap_b2:
        run_trends_btn = st.button("🔥 Hunt Viral Topics", width="stretch")
    with ap_b3:
        run_audit_btn = st.button("📊 Run Performance Audit", width="stretch")
    with ap_b4:
        run_comm_btn = st.button("💬 Sync Comments & Inbox", width="stretch")

    if run_full_ap:
        if not gemini_key.strip() or not stock_key.strip():
            st.error("Gemini API Key and Stock Footage API Key are required in the sidebar.")
        else:
            ap_bar = st.progress(0.0, text="Starting Full Daily Autopilot Cycle...")
            ap_logs: list[str] = []
            with st.status("Running Autonomous Daily Autopilot...", expanded=True) as ap_box:
                ap_log_box = st.empty()

                def _ap_cb(stage: str, pct: float, msg: str) -> None:
                    ap_bar.progress(max(0.0, min(1.0, pct)), text=f"{int(pct * 100)}% — {msg}")
                    ap_logs.append(f"- **[{stage.upper()}]** {msg}")
                    ap_log_box.markdown("\n".join(ap_logs))

                try:
                    engine = _make_autopilot_engine()
                    out = engine.run_daily_cycle(preferred_format=video_format, progress_cb=_ap_cb)
                    st.session_state["last_result"] = out["video_result"]
                    st.session_state["ap_trends"] = out["trends"]
                    st.session_state["ap_audit"] = out["audit"]
                    st.session_state["ap_community"] = out["community"]
                    ap_box.update(label="Daily Autopilot Cycle Complete!", state="complete", expanded=False)
                    st.success(f"Video produced automatically: {out['report']['video_title']}")
                except Exception as exc:
                    ap_box.update(label="Autopilot failed", state="error", expanded=True)
                    st.exception(exc)

    if run_trends_btn:
        if not gemini_key.strip():
            st.error("Enter Gemini API Key in the sidebar.")
        else:
            with st.spinner(f"Hunting live trends for '{ap_niche}' ({ap_region})..."):
                try:
                    engine = _make_autopilot_engine()
                    st.session_state["ap_trends"] = engine.hunt_viral_topics(preferred_format=video_format.value)
                except Exception as exc:
                    st.error(f"Trend hunt failed: {exc}")

    if run_audit_btn:
        if not gemini_key.strip():
            st.error("Enter Gemini API Key in the sidebar.")
        else:
            with st.spinner("Pulling YouTube/Facebook analytics & auditing performance..."):
                try:
                    engine = _make_autopilot_engine()
                    metrics, audit = engine.run_analytics_audit()
                    st.session_state["ap_metrics"] = metrics
                    st.session_state["ap_audit"] = audit
                except Exception as exc:
                    st.error(f"Audit failed: {exc}")

    if run_comm_btn:
        if not gemini_key.strip():
            st.error("Enter Gemini API Key in the sidebar.")
        else:
            with st.spinner("Checking YouTube/Facebook comments & inbox messages..."):
                try:
                    engine = _make_autopilot_engine()
                    st.session_state["ap_community"] = engine.run_community_cycle()
                except Exception as exc:
                    st.error(f"Community sync failed: {exc}")

    # Display Trend Hunter Results
    ap_trends = st.session_state.get("ap_trends")
    if ap_trends:
        st.divider()
        st.markdown(f"### 🔥 Top Viral Topics Found (Winner: `{ap_trends.selected_topic}`)")
        for cand in ap_trends.candidates:
            with st.container(border=True):
                tc1, tc2 = st.columns([4, 1])
                with tc1:
                    st.markdown(f"**[{cand.viral_score}/100] {cand.topic}**  — _{cand.target_platform}_ (`{cand.source}`)")
                    st.write(f"**Hook:** {cand.hook_angle}")
                    st.caption(f"Why viral: {cand.why_viral}")
                with tc2:
                    if st.button("🎬 Make This", key=f"make_trend_{cand.topic[:25]}", width="stretch"):
                        if not stock_key.strip():
                            st.error("Enter Stock API Key in sidebar.")
                        else:
                            cfg = _build_pipeline_config()
                            pipe = VideoPipeline(cfg)
                            _run_render_with_progress(pipe, cand.topic)

    # Display Analytics Audit & AI Learning Memory
    ap_audit = st.session_state.get("ap_audit")
    st.divider()
    mem_col1, mem_col2 = st.columns(2, gap="large")
    with mem_col1:
        st.markdown("### 🧠 AI Self-Learning Memory (Active on Every Video)")
        fresh_mem = ap_store.load_memory()
        if fresh_mem.get("last_audit_summary"):
            st.info(fresh_mem["last_audit_summary"])
        if fresh_mem.get("actionable_rules"):
            st.markdown("**Active Optimization Rules:**")
            for r in fresh_mem["actionable_rules"]:
                st.markdown(f"- {r}")
        if fresh_mem.get("viewer_improvements"):
            st.markdown("**Accepted Viewer Improvements:**")
            for imp in fresh_mem["viewer_improvements"]:
                st.markdown(f"- ✅ {imp}")
        if not fresh_mem.get("actionable_rules") and not fresh_mem.get("viewer_improvements"):
            st.caption("No analytics rules learned yet. Connect YouTube/Facebook or test viewer suggestions below.")

        if ap_audit and ap_audit.failure_causes:
            st.markdown("**Why Underperforming Videos Failed:**")
            for cause in ap_audit.failure_causes:
                st.warning(cause)

    with mem_col2:
        st.markdown("### 💬 Live Inbox, Comments & Viewer Suggestions")
        ap_comm = st.session_state.get("ap_community")
        if ap_comm and ap_comm.get("items"):
            for row in ap_comm["items"]:
                with st.container(border=True):
                    st.markdown(f"**{row['author']} ({row['platform']}):** {row['viewer_text']}")
                    st.markdown(f"**🤖 AI Reply:** {row['ai_reply']}")
                    if row["suggestion"]:
                        badge = "✅ ACCEPTED" if row["accepted"] else "❌ REJECTED"
                        st.caption(
                            f"Suggestion ({row['suggestion_type']}): **{row['suggestion']}** — {badge} ({row['reason']})"
                        )
        else:
            st.caption("Click **💬 Sync Comments & Inbox** above to fetch live YouTube & Facebook comments/messages.")

        pending_sugs = ap_store.get_pending_topic_suggestions()
        if pending_sugs:
            st.markdown(f"**📥 Queued Viewer Topic Suggestions ({len(pending_sugs)}):**")
            for ps in pending_sugs[:5]:
                st.markdown(f"- {ps.get('suggestion_summary')}")

# ---------------------------------------------------------------------------
# TAB 1: Generate Video + Interactive Script Editor + YouTube SEO Pack
# ---------------------------------------------------------------------------
with tab_generate:
    topic = st.text_area(
        "Topic or Content Prompt",
        placeholder="Example: পাইথন অটোমেশনের ৫টি দারুণ ট্রিক অথবা বাংলাদেশের রহস্যময় ভূতের গল্প",
        height=95,
    )

    btn_col1, btn_col2 = st.columns(2, gap="medium")
    with btn_col1:
        script_only_clicked = st.button(
            "📝 Step 1: Generate Script Only (Edit Before Render)",
            width="stretch",
        )
    with btn_col2:
        quick_generate_clicked = st.button(
            "⚡ Quick Generate (Auto Script + Video)",
            type="primary",
            width="stretch",
        )

    if script_only_clicked or quick_generate_clicked:
        if not topic.strip():
            st.error("Please enter a topic or prompt first.")
        elif not gemini_key.strip() or not stock_key.strip():
            st.error(
                f"Both Gemini API Key and {stock_provider.title()} API Key are required in the sidebar or .env file."
            )
        elif voice_provider == "cloned" and not selected_cloned_id:
            st.error("Please save your voice in the 'Voice Clone Studio' tab first, or choose Gemini/Edge TTS.")
        else:
            config = _build_pipeline_config()
            pipeline = VideoPipeline(config)
            if script_only_clicked:
                with st.spinner(f"Generating editable {language} ({content_style}) script & SEO pack..."):
                    try:
                        draft = pipeline.generate_script_only(topic=topic.strip(), video_format=video_format)
                        st.session_state["draft_script"] = draft
                    except Exception as exc:
                        st.error(f"Script generation failed: {exc}")
            else:
                _run_render_with_progress(pipeline, topic.strip())

    # Interactive Human-in-the-Loop Script Editor
    draft_script: VideoScript | None = st.session_state.get("draft_script")
    if draft_script is not None:
        st.divider()
        st.subheader("📝 Interactive Script Editor (Review & Edit Before Rendering)")
        st.caption("তুমি চাইলে যেকোনো সিনের বাংলা/ইংরেজি টেক্সট বা স্টক ফুটেজ কুয়েরি এডিট করে নিচের বাটনে ক্লিক করে ভিডিও রেন্ডার করতে পারো।")

        edited_title = st.text_input("Video Title", value=draft_script.title, key="edit_title")
        edited_desc = st.text_area("Short Summary", value=draft_script.description, height=70, key="edit_desc")

        edited_scenes: list[Scene] = []
        for idx, sc in enumerate(draft_script.scenes):
            with st.container(border=True):
                st.markdown(f"**Scene {sc.scene_number} — {sc.section}**")
                new_narr = st.text_area(
                    "Narration",
                    value=sc.narration,
                    height=80,
                    key=f"edit_narr_{idx}",
                )
                q_col1, q_col2 = st.columns(2)
                with q_col1:
                    new_vq = st.text_input(
                        "Stock Visual Query (English)",
                        value=sc.visual_query,
                        key=f"edit_vq_{idx}",
                    )
                with q_col2:
                    new_fq = st.text_input(
                        "Fallback Visual Query (English)",
                        value=sc.fallback_query,
                        key=f"edit_fq_{idx}",
                    )
                edited_scenes.append(
                    Scene(
                        scene_number=sc.scene_number,
                        section=sc.section,
                        narration=new_narr.strip() or sc.narration,
                        visual_query=new_vq.strip() or sc.visual_query,
                        fallback_query=new_fq.strip() or sc.fallback_query,
                    )
                )

        ed_btn1, ed_btn2 = st.columns([2, 1])
        with ed_btn1:
            render_edited_clicked = st.button(
                "🎬 Render Video from Edited Script",
                type="primary",
                width="stretch",
            )
        with ed_btn2:
            if st.button("Discard Draft", width="stretch"):
                st.session_state.pop("draft_script", None)
                st.rerun()

        if render_edited_clicked:
            updated_script = VideoScript(
                title=edited_title.strip() or draft_script.title,
                description=edited_desc.strip() or draft_script.description,
                video_format=draft_script.video_format,
                scenes=edited_scenes,
                seo=draft_script.seo,
            )
            config = _build_pipeline_config()
            pipeline = VideoPipeline(config)
            _run_render_with_progress(pipeline, updated_script)

    # Completed Video Result + YouTube SEO Pack
    last_result: PipelineResult | None = st.session_state.get("last_result")
    if last_result:
        st.divider()
        col_video, col_script = st.columns([1.15, 1.0], gap="large")

        with col_video:
            st.subheader(last_result.script.title)
            st.caption(
                f"Format: {last_result.script.video_format.value.title()} | "
                f"Duration: {last_result.total_duration:.1f}s | "
                f"Scenes: {len(last_result.script.scenes)}"
            )

            if last_result.video_path.exists():
                video_bytes = last_result.video_path.read_bytes()
                st.video(video_bytes)

                dl_col1, dl_col2, dl_col3 = st.columns(3)
                with dl_col1:
                    st.download_button(
                        label="Download MP4",
                        data=video_bytes,
                        file_name=last_result.video_path.name,
                        mime="video/mp4",
                        width="stretch",
                    )
                with dl_col2:
                    if last_result.subtitle_path and last_result.subtitle_path.exists():
                        st.download_button(
                            label="Download SRT",
                            data=last_result.subtitle_path.read_bytes(),
                            file_name=last_result.subtitle_path.name,
                            mime="application/x-subrip",
                            width="stretch",
                        )
                with dl_col3:
                    if last_result.script_json_path.exists():
                        st.download_button(
                            label="Download Script JSON",
                            data=last_result.script_json_path.read_bytes(),
                            file_name=last_result.script_json_path.name,
                            mime="application/json",
                            width="stretch",
                        )

                if telegram_bot_token.strip() and telegram_chat_id.strip():
                    if st.button("📤 Send Video to Telegram", key="send_tg_latest", width="stretch"):
                        with st.spinner("Uploading MP4 to Telegram..."):
                            ok, msg = send_to_telegram(telegram_bot_token, telegram_chat_id, last_result)
                            if ok:
                                st.success(msg)
                            else:
                                st.error(msg)

            if last_result.warnings:
                with st.expander(f"Warnings ({len(last_result.warnings)})", expanded=False):
                    for warning in last_result.warnings:
                        st.warning(warning)

        with col_script:
            res_tab_script, res_tab_seo = st.tabs(["📜 Script", "📈 YouTube SEO & Thumbnail"])

            with res_tab_script:
                st.write(last_result.script.description)
                for scene in last_result.script.scenes:
                    with st.container(border=True):
                        st.markdown(f"**Scene {scene.scene_number} — {scene.section}**")
                        st.write(scene.narration)
                        st.caption(f"Stock query: `{scene.visual_query}` (fallback: `{scene.fallback_query}`)")

            with res_tab_seo:
                seo = last_result.script.seo
                if seo.viral_titles:
                    st.markdown("**🔥 Viral Title Options**")
                    for idx, t in enumerate(seo.viral_titles, start=1):
                        st.code(t, language=None)

                if seo.youtube_description:
                    st.markdown("**📝 YouTube Description**")
                    st.text_area(
                        "Copy Description",
                        value=seo.youtube_description,
                        height=110,
                        label_visibility="collapsed",
                    )

                if seo.hashtags:
                    st.markdown("**#️⃣ Hashtags**")
                    st.code(" ".join(seo.hashtags), language=None)

                if seo.tags:
                    st.markdown("**🏷️ SEO Tags**")
                    st.code(", ".join(seo.tags), language=None)

                if seo.thumbnail_prompt:
                    st.markdown("**🖼️ AI Thumbnail Prompt**")
                    st.caption(seo.thumbnail_prompt)
                    if st.button("✨ Generate AI Thumbnail Image", width="stretch"):
                        if not gemini_key.strip():
                            st.error("Enter Gemini API Key in sidebar.")
                        else:
                            with st.spinner("Generating high-CTR thumbnail with Gemini..."):
                                img_gen = AIImageGenerator(api_key=gemini_key.strip())
                                thumb_path = last_result.video_path.parent / "thumbnail.png"
                                orient = "portrait" if last_result.script.video_format == VideoFormat.SHORT else "landscape"
                                generated = img_gen.generate_scene_image(
                                    visual_query=seo.thumbnail_prompt,
                                    narration=last_result.script.title,
                                    orientation=orient,
                                    dest_png=thumb_path,
                                )
                                if generated and generated.exists():
                                    st.session_state["generated_thumbnail"] = generated.read_bytes()
                                else:
                                    st.error("Thumbnail generation failed or rate-limited.")

                    thumb_bytes = st.session_state.get("generated_thumbnail")
                    if thumb_bytes:
                        st.image(thumb_bytes, caption="Generated AI Thumbnail", width="stretch")
                        st.download_button(
                            "Download Thumbnail PNG",
                            data=thumb_bytes,
                            file_name="thumbnail.png",
                            mime="image/png",
                            width="stretch",
                        )

# ---------------------------------------------------------------------------
# TAB 2: Batch Queue
# ---------------------------------------------------------------------------
with tab_batch:
    st.subheader("Batch Video Queue")
    st.write("একবারে একাধিক টপিক (প্রতি লাইনে একটি) দিয়ে কিউতে বসিয়ে দাও — সবগুলো একের পর এক অটোমেটিক তৈরি হবে।")

    batch_input = st.text_area(
        "Topics List (one topic per line)",
        placeholder=(
            "পাইথন অটোমেশনের ৫টি ট্রিক\n"
            "বাংলাদেশের রহস্যময় ৩টি জায়গা\n"
            "AI দিয়ে কীভাবে সময় বাঁচাবেন"
        ),
        height=160,
    )

    if st.button("🚀 Start Batch Generation", type="primary", width="stretch"):
        topics_list = [line.strip() for line in batch_input.splitlines() if line.strip()]
        if not topics_list:
            st.error("Please enter at least one topic (one per line).")
        elif not gemini_key.strip() or not stock_key.strip():
            st.error(
                f"Both Gemini API Key and {stock_provider.title()} API Key are required in the sidebar."
            )
        elif voice_provider == "cloned" and not selected_cloned_id:
            st.error("Please save your voice in 'Voice Clone Studio' first, or choose Gemini/Edge TTS.")
        else:
            config = _build_pipeline_config()
            pipeline = VideoPipeline(config)

            overall_bar = st.progress(0.0, text=f"Starting batch of {len(topics_list)} videos...")
            batch_results: list[dict] = []

            for idx, item_topic in enumerate(topics_list, start=1):
                with st.status(f"[{idx}/{len(topics_list)}] Processing: {item_topic}", expanded=True) as box:
                    sub_bar = st.progress(0.0, text="Initializing...")

                    def _batch_cb(stage: str, pct: float, msg: str, _bar=sub_bar) -> None:
                        _bar.progress(max(0.0, min(1.0, pct)), text=f"[{stage.upper()}] {msg}")

                    try:
                        res = pipeline.run(
                            topic=item_topic,
                            video_format=video_format,
                            progress_cb=_batch_cb,
                        )
                        box.update(label=f"[{idx}/{len(topics_list)}] Done: {res.script.title}", state="complete", expanded=False)
                        batch_results.append(
                            {
                                "Topic": item_topic,
                                "Title": res.script.title,
                                "Duration (s)": round(res.total_duration, 1),
                                "Status": "Success",
                                "Output": str(res.video_path),
                            }
                        )
                    except Exception as exc:
                        box.update(label=f"[{idx}/{len(topics_list)}] Failed: {item_topic}", state="error", expanded=True)
                        st.error(str(exc))
                        batch_results.append(
                            {
                                "Topic": item_topic,
                                "Title": "-",
                                "Duration (s)": 0.0,
                                "Status": f"Failed: {exc}",
                                "Output": "-",
                            }
                        )

                overall_bar.progress(idx / len(topics_list), text=f"Completed {idx}/{len(topics_list)} topics")

            st.subheader("Batch Summary")
            st.dataframe(batch_results, width="stretch")
            st.info("সব তৈরি করা ভিডিও **🗂️ Project History** ট্যাবে দেখতে ও ডাউনলোড করতে পারবে।")

# ---------------------------------------------------------------------------
# TAB 3: Project History
# ---------------------------------------------------------------------------
with tab_history:
    st.subheader("Project History")
    out_root = Path(output_dir.strip() or "output")
    history_runs = list_history_runs(out_root)

    if not history_runs:
        st.caption(f"No rendered videos found in `{out_root}` yet.")
    else:
        st.caption(f"Found {len(history_runs)} generated video(s) in `{out_root}`.")
        for run in history_runs:
            loaded_script: VideoScript | None = None
            if run["script_json"]:
                try:
                    loaded_script = VideoScript.model_validate_json(
                        run["script_json"].read_text(encoding="utf-8")
                    )
                except Exception:
                    loaded_script = None

            header_title = loaded_script.title if loaded_script else run["run_id"]
            with st.expander(f"🎬 {header_title}  ({run['size_mb']:.1f} MB — {run['run_id']})", expanded=False):
                h_col1, h_col2 = st.columns([1.15, 1.0], gap="large")
                with h_col1:
                    mp4_bytes = run["video_path"].read_bytes()
                    st.video(mp4_bytes)

                    b1, b2, b3, b4 = st.columns(4)
                    with b1:
                        st.download_button(
                            "MP4",
                            data=mp4_bytes,
                            file_name=run["video_path"].name,
                            mime="video/mp4",
                            key=f"hist_mp4_{run['run_id']}",
                            width="stretch",
                        )
                    with b2:
                        if run["srt_path"]:
                            st.download_button(
                                "SRT",
                                data=run["srt_path"].read_bytes(),
                                file_name=run["srt_path"].name,
                                mime="application/x-subrip",
                                key=f"hist_srt_{run['run_id']}",
                                width="stretch",
                            )
                    with b3:
                        if telegram_bot_token.strip() and telegram_chat_id.strip() and loaded_script:
                            if st.button("📤 Telegram", key=f"hist_tg_{run['run_id']}", width="stretch"):
                                hist_result = PipelineResult(
                                    run_id=run["run_id"],
                                    script=loaded_script,
                                    video_path=run["video_path"],
                                    subtitle_path=run["srt_path"],
                                    script_json_path=run["script_json"],
                                    total_duration=0.0,
                                    warnings=[],
                                )
                                ok, msg = send_to_telegram(telegram_bot_token, telegram_chat_id, hist_result)
                                if ok:
                                    st.success(msg)
                                else:
                                    st.error(msg)
                    with b4:
                        if st.button("🗑️ Delete", key=f"hist_del_{run['run_id']}", width="stretch"):
                            shutil.rmtree(run["run_dir"], ignore_errors=True)
                            st.rerun()

                with h_col2:
                    if loaded_script:
                        st.write(loaded_script.description)
                        if loaded_script.seo.hashtags:
                            st.code(" ".join(loaded_script.seo.hashtags), language=None)
                        if loaded_script.seo.tags:
                            st.caption("Tags: " + ", ".join(loaded_script.seo.tags))
                        if run["thumb_path"]:
                            st.image(str(run["thumb_path"]), caption="Saved Thumbnail", width="stretch")
                    else:
                        st.caption(f"File: `{run['video_path']}`")

# ---------------------------------------------------------------------------
# TAB 4: Voice Clone Studio
# ---------------------------------------------------------------------------
with tab_clone:
    st.subheader("Add & Save Your Voice (Gemini Voice Replication)")
    clone_lang = voice_language()
    microphone_help()
    clone_name = st.text_input("Voice Profile Name", value="My Voice", placeholder="e.g., My Documentary Voice")

    col_src, col_con = st.columns(2, gap="large")
    with col_src:
        st.markdown("#### 1. Voice Sample (10–30 sec)")
        reading_prompt(clone_lang)
        src_mic = record_voice("clone_src_mic_" + clone_lang)
        src_upload = st.file_uploader(
            "Or Upload Voice Sample",
            type=["wav", "mp3", "m4a", "ogg", "webm"],
            key="clone_src_upload_" + clone_lang,
        )

    with col_con:
        st.markdown("#### 2. Consent Audio (5–20 sec)")
        reading_prompt(clone_lang, consent=True)
        con_mic = record_voice("clone_con_mic_" + clone_lang,consent=True)
        con_upload = st.file_uploader(
            "Or Upload Consent Audio",
            type=["wav", "mp3", "m4a", "ogg", "webm"],
            key="clone_con_upload_" + clone_lang,
        )

    set_default = st.checkbox("Set as default voice for all future videos", value=True)

    if st.button("Create & Save Cloned Voice", type="primary", width="stretch"):
        source_file = src_upload or src_mic
        consent_file = con_upload or con_mic

        if not gemini_key.strip():
            st.error("Please enter your Gemini API Key in the sidebar first.")
        elif not clone_name.strip():
            st.error("Please enter a Voice Profile Name.")
        elif source_file is None or consent_file is None:
            st.error("Both a Voice Sample (10–30s) and a Consent Audio recording are required.")
        else:
            with st.spinner("Converting audio and creating your persistent cloned voice on Gemini..."):
                try:
                    profile = voice_manager.create_cloned_voice(
                        api_key=gemini_key.strip(),
                        display_name=clone_name.strip(),
                        source_audio_bytes=source_file.getvalue(),
                        source_filename=getattr(source_file, "name", "source.wav"),
                        consent_audio_bytes=consent_file.getvalue(),
                        consent_filename=getattr(consent_file, "name", "consent.wav"),
                        set_as_default=set_default,
                    )
                    st.success(f"Cloned voice '{profile.name}' saved! Voice ID: `{profile.voice_id}`")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Voice cloning failed: {exc}")

    st.divider()
    st.subheader("Saved Cloned Voices")

    if not saved_clones:
        st.caption("এখনো কোনো ভয়েস সেভ করা হয়নি। উপরে তোমার ভয়েস স্যাম্পল যোগ করো।")
    else:
        test_text = st.text_input(
            "Test Preview Text",
            value="নমস্কার! এটি আমার ক্লোন করা ভয়েস দিয়ে তৈরি অটোমেটেড ভিডিওর ভয়েসওভার।",
        )
        for profile in saved_clones:
            with st.container(border=True):
                c1, c2, c3, c4 = st.columns([2.5, 1.1, 1.1, 0.9])
                with c1:
                    badge = " ✅ **Default**" if profile.is_default else ""
                    st.markdown(f"**{profile.name}**{badge}")
                    st.caption(f"ID: `{profile.voice_id}` | Created: {profile.created_at}")
                with c2:
                    if st.button("🔊 Test Voice", key=f"test_{profile.voice_id}", width="stretch"):
                        if not gemini_key.strip():
                            st.error("Enter Gemini API Key in sidebar to test.")
                        else:
                            with st.spinner("Generating voice preview..."):
                                try:
                                    vg = VoiceoverGenerator(
                                        gemini_api_key=gemini_key.strip(),
                                        provider="cloned",
                                        cloned_voice_id=profile.voice_id,
                                        speed=voice_speed,
                                    )
                                    with tempfile.TemporaryDirectory() as tmp:
                                        out_audio, _ = vg.synthesize(test_text, Path(tmp) / "preview")
                                        st.session_state[f"preview_{profile.voice_id}"] = out_audio.read_bytes()
                                except Exception as exc:
                                    st.error(f"Preview failed: {exc}")
                with c3:
                    if not profile.is_default:
                        if st.button("Set Default", key=f"def_{profile.voice_id}", width="stretch"):
                            voice_manager.set_default(profile.voice_id)
                            st.rerun()
                with c4:
                    if st.button("Delete", key=f"del_{profile.voice_id}", width="stretch"):
                        voice_manager.delete_profile(profile.voice_id, api_key=gemini_key.strip())
                        st.rerun()

                preview_bytes = st.session_state.get(f"preview_{profile.voice_id}")
                if preview_bytes:
                    st.audio(preview_bytes, format="audio/wav")
