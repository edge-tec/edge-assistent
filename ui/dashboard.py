"""Unified All-in-One Master Dashboard — Edge Assistant, Video Studio, Voice Clone, Analytics & OAuth."""

from __future__ import annotations

import os
from dataclasses import replace
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from config.settings import Settings, setup_logging
from database.community_db import CommunityDB
from database.db import VideoBrainDB
from modules.output_media import list_output_videos
from modules.analytics_fetcher import AnalyticsFetcher
from modules.fb_reels import FacebookReelsManager
from modules.feedback_loop import FeedbackLoop
from modules.gemini_client import GeminiBrain
from modules.script_generator import GeneratedScript, ScriptGenerator, ScriptScene
from modules.topic_hunter import TopicHunter
from modules.yt_comment_poller import YouTubeCommentPoller
from scripts.auth_youtube import authenticate_youtube
from src.ai_visuals import AIImageGenerator
from src.publisher import list_history_runs
from src.voice_cloner import VoiceCloneManager
from src.voiceover import VoiceoverGenerator
from ui.video_calendar import render_calendar
from ui.operations import render_operations
from ui.executive_tabs import render_bookings_tab, render_knowledge_tab
from ui.youtube_connect_ui import render_youtube_connect_hub
from modules.operations import Ops
from ui.voice_tab import render_voice_tab

ENV_PATH = PROJECT_ROOT / ".env"
ASSETS_DIR = PROJECT_ROOT / "assets"
ASSETS_DIR.mkdir(parents=True, exist_ok=True)


def save_env_settings(updates: dict[str, str]) -> None:
    """Persist settings into .env AND immediately apply them to os.environ in real time."""
    existing: dict[str, str] = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                existing[k.strip()] = v.strip()

    for k, v in updates.items():
        clean_val = str(v).strip()
        existing[k] = clean_val
        os.environ[k] = clean_val

    ENV_PATH.write_text("\n".join(f"{k}={v}" for k, v in existing.items()) + "\n", encoding="utf-8")


load_dotenv(ENV_PATH, override=True)
settings = Settings()
setup_logging(settings)
db = VideoBrainDB(settings.db_path)
comm_db = CommunityDB(settings.db_path)
voice_manager = VoiceCloneManager(settings.voices_dir)

st.set_page_config(
    page_title="Edge Assistant — AI Executive & Growth Studio",
    page_icon=":material/auto_awesome:",
    layout="wide",
    initial_sidebar_state="auto",
)

from ui.login import require_admin
from ui.clone_recorder import record_voice, microphone_help, voice_language, reading_prompt
st.html(Path(__file__).with_name("workspace.css"))
require_admin()

# ==============================================================================
# Light & Dark Theme State (Default: Crisp Light matching reference UI)
# ==============================================================================
if "ui_theme" not in st.session_state:
    st.session_state["ui_theme"] = "light"
if "active_nav_page" not in st.session_state:
    st.session_state["active_nav_page"] = "voice"


st.html(f'<div class="edge-{st.session_state.ui_theme}" hidden></div>')

default_clone = voice_manager.get_default_profile()
yt_connected = settings.youtube_token_file.exists()

clone_label = f"Cloned: {default_clone.name}" if (default_clone and settings.use_cloned_voice) else f"Voice: {settings.tts_voice}"
yt_label = "YouTube token saved" if yt_connected else "YouTube Pending"
engine_mode = "DRY RUN" if settings.dry_run else "LIVE ENGINE"

videos = db.list_videos(limit=100)
analytics = db.list_analytics_overview(limit=100)
learnings = db.list_all_learnings(limit=100)
suggestions = db.list_all_suggestions(limit=100)
interactions = db.list_interactions(limit=100)

MENU_GROUPS = [
    (
        "",
        [
            ("voice", "Assistant", ":material/auto_awesome:"),
            ("drafts", "Drafts", ":material/description:"),
            ("bookings", "Bookings", ":material/calendar_today:"),
            ("knowledge", "Knowledge", ":material/layers:"),
        ],
    ),
    (
        "STUDIO",
        [
            ("yt_studio", "Autonomous YT Studio", ":material/movie_edit:"),
            ("voice_render_studio", "Voice & Render Studio", ":material/record_voice_over:"),
            ("studio", "Video Studio", ":material/smart_display:"),
            ("skills", "Skill Studio", ":material/school:"),
            ("video_folder", "Video Library", ":material/video_library:"),
            ("calendar", "Calendar", ":material/calendar_month:"),
            ("clone", "Voice Clone", ":material/graphic_eq:"),
            ("fb_reels", "FB Reels Hub", ":material/smartphone:"),
            ("multi", "Multi-Platform", ":material/public:"),
            ("batch", "Batch & History", ":material/inventory_2:"),
        ],
    ),
    (
        "INSIGHTS",
        [
            ("fb_page", "Facebook Page", ":material/thumb_up:"),
            ("intelligence", "YouTube Research", ":material/travel_explore:"),
            ("spy", "Trend Spy & A/B", ":material/trending_up:"),
            ("analytics", "Analytics", ":material/bar_chart:"),
            ("reports", "Task Reports", ":material/assignment:"),
            ("finance", "Finance", ":material/payments:"),
            ("community", "Suggestions", ":material/forum:"),
        ],
    ),
    (
        "SYSTEM",
        [
            ("task_center", "Task & Failover Hub", ":material/hub:"),
            ("ai_engines", "AI Engines & Failover", ":material/neurology:"),
            ("health", "Integration Health", ":material/health_and_safety:"),
            ("settings", "Settings", ":material/settings:"),
            ("ops", "System & Jobs", ":material/monitoring:"),
        ],
    ),
]

from modules.executive_actions import ExecutiveActionEngine as _NavDraftEng
from modules.video_folder import list_review_videos as _nav_review_videos

review_videos = _nav_review_videos(settings=settings, db=db)
_pending_vids_count = len(review_videos)
_drafts_count = len(_NavDraftEng(settings=settings).list_deliverables(limit=100))
pages = {key: (label, icon) for _, group in MENU_GROUPS for key, label, icon in group}
requested = st.query_params.get("page")
if requested in pages:
    st.session_state.active_nav_page = requested
    del st.query_params["page"]


def navigate(key):
    st.session_state.active_nav_page = key
    st.session_state.sidebar_menu_search = ""


def switch_theme():
    st.session_state.ui_theme = "dark" if st.session_state.ui_theme == "light" else "light"


with st.sidebar:
    st.html('<div class="edge-brand"><i class="edge-mark"></i>Edge Assistant Pro</div>')
    nav_search = st.text_input(
        "Search menu",
        placeholder="Search...",
        label_visibility="collapsed",
        key="sidebar_menu_search",
    ).strip().lower()

    badge_map = {
        "video_folder": _pending_vids_count,
        "drafts": _drafts_count,
    }

    for group_title, items in MENU_GROUPS:
        matched = [(pk, lbl, ic) for pk, lbl, ic in items
                   if not nav_search or nav_search in lbl.lower() or nav_search in group_title.lower()]
        if not matched:
            continue
        if group_title:
            st.markdown(f"<div class='nav-group-label'>{group_title}</div>", unsafe_allow_html=True)
        for page_key, label, icon in matched:
            is_active = st.session_state["active_nav_page"] == page_key
            cnt = badge_map.get(page_key, 0)
            disp_label = f"{label}  ({cnt})" if cnt > 0 else label
            st.button(disp_label, icon=icon, key=f"nav_btn_{page_key}",
                      type="primary" if is_active else "secondary", width="stretch",
                      on_click=navigate, args=(page_key,))
    light = st.session_state.ui_theme == "light"
    st.button("Dark mode" if light else "Light mode", key="theme_switch",
              icon=":material/dark_mode:" if light else ":material/light_mode:",
              width="stretch", on_click=switch_theme)
    st.caption(f"{engine_mode} · {yt_label}")
    st.caption(clone_label)

active_page = st.session_state.active_nav_page
with st.container(key="mobile_dock"):
    slots = st.columns(4)
    for slot, key, label in zip(slots, ("voice","studio","video_folder"), ("Assistant","Studio","Library")):
        slot.button(label, icon=pages[key][1], width="stretch", key=f"dock_{key}",
                    type="primary" if key == active_page else "secondary",
                    on_click=navigate, args=(key,))
    with slots[-1].popover("More", key=f"more_menu_{active_page}", icon=":material/more_horiz:", width="stretch"):
        for key, (name, icon) in pages.items():
            if key not in ("voice", "studio", "video_folder"):
                st.button(name, key=f"more_{key}", icon=icon, width="stretch",
                          on_click=navigate, args=(key,))
        st.button("Switch theme", icon=":material/contrast:", on_click=switch_theme)

if active_page != "voice" and active_page in pages:
    st.html(f'<div class="edge-page"><strong>{pages[active_page][0]}</strong>'
            f'<span>{engine_mode} · {yt_label}</span></div>')

if active_page == "health":
    from ui.integration_health_ui import render_integration_health_dashboard

    render_integration_health_dashboard(settings=settings, save_env_fn=save_env_settings)

if active_page == "video_folder":
    query = st.text_input("Search videos", placeholder="Search by title, topic or filename").casefold().strip()
    results = [v for v in review_videos if query in " ".join((v["title"], v["topic"], v["name"])).casefold()]
    if not results:
        st.info("No matching videos." if review_videos else "Your rendered videos will appear here.")
        st.button("New video", icon=":material/videocam:", on_click=navigate, args=("studio",))
    else:
        count = (len(results)+8)//9
        page = st.selectbox("Page", range(1,count+1)) if count > 1 else 1
        for index, item in enumerate(results[(page-1)*9:page*9]):
            if index % 3 == 0:
                cards = st.columns(3)
            with cards[index % 3].container(border=True):
                st.text(item["title"])
                path = Path(item["path"])
                if path.is_file() and path.resolve().is_relative_to(Path(settings.output_dir).resolve()):
                    st.video(str(path))
                    st.caption(f'{item["created_at"]} · {item["size_mb"]} MB')
                else:
                    st.warning("Video unavailable")

if active_page in ("intelligence","video_research","niche"):
    from ui.intelligence import render_hub
    if active_page != "intelligence":
        st.session_state["hub_next"] = "Viral Video Finder" if active_page=="video_research" else "Niche Finder"
        st.session_state["active_nav_page"] = "intelligence"
    render_hub(settings,save_env_settings)

if active_page == "drafts":
    from modules.executive_actions import DRAFTS_DIR, ExecutiveActionEngine

    draft_eng = ExecutiveActionEngine(settings=settings)
    st.subheader("📂 এজেন্ট ড্রাফট ফোল্ডার (রিয়েল-টাইম লিস্ট ও ডিটেইলস)")
    st.caption(f"📁 ফিজিক্যাল ফোল্ডার: `{DRAFTS_DIR}` — Edge Assistant-এর তৈরি সব পোস্ট, ক্লায়েন্ট প্রপোজাল ও ড্রাফট এখানে রিয়েল-টাইমে জমা হয়।")

    df1, df2, df3 = st.columns([1.2, 2.2, 0.8])
    with df1:
        d_filter = st.selectbox(
            "ক্যাটাগরি ফিল্টার",
            ["all", "facebook_post", "client_proposal"],
            format_func=lambda x: {"all": "📂 সব ড্রাফট", "facebook_post": "📘 ফেসবুক পোস্ট", "client_proposal": "💼 ক্লায়েন্ট প্রপোজাল"}.get(x, x),
            key="dash_draft_filter",
        )
    with df2:
        d_query = st.text_input("ড্রাফট সার্চ করুন", placeholder="টাইটেল বা কন্টেন্ট দিয়ে খুঁজুন...", key="dash_draft_search")
    with df3:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        if st.button("🔄 রিফ্রেশ", width="stretch", key="dash_draft_refresh"):
            st.rerun()

    draft_items = draft_eng.list_deliverables(limit=100, action_type=d_filter, query=d_query)
    if not draft_items:
        st.info("ড্রাফট ফোল্ডারে এখনো কোনো ড্রাফট নেই। Edge Assistant-কে ভয়েসে বলুন বা Executive Actions থেকে তৈরি করুন।")
    else:
        dl_col, dr_col = st.columns([1.05, 1.55])
        with dl_col:
            st.markdown(f"**ফোল্ডার লিস্ট ({len(draft_items)}টি ড্রাফট):**")
            labels = {
                it["id"]: f"{'💼' if it['action_type']=='client_proposal' else '📘'} #{it['id']} — {it['title'][:42]} [{it['status']}]"
                for it in draft_items
            }
            selected_did = st.radio(
                "যেকোনো ড্রাফট সিলেক্ট করুন",
                options=[it["id"] for it in draft_items],
                format_func=lambda i: labels[i],
                key="dash_selected_draft_id",
            )
        with dr_col:
            sel = next((it for it in draft_items if it["id"] == selected_did), draft_items[0])
            st.markdown(f"#### 📄 #{sel['id']} — {sel['title']}")
            st.caption(
                f"স্ট্যাটাস: **{sel['status']}** | ধরন: `{sel['action_type']}` | "
                f"ফাইল: `drafts/{sel.get('file_name', '')}` | শব্দ: **{sel.get('word_count', 0)}** | সময়: `{sel.get('created_at', '')}`"
            )
            edit_t = st.text_input("টাইটেল", value=sel["title"], key=f"dash_dt_{sel['id']}")
            edit_c = st.text_area("সম্পূর্ণ ড্রাফট ডিটেইলস (এডিটযোগ্য)", value=sel["content"], height=260, key=f"dash_dc_{sel['id']}")

            da1, da2, da3, da4, da5 = st.columns(5)
            with da1:
                if st.button("💾 সেভ", type="primary", width="stretch", key=f"dash_dsave_{sel['id']}"):
                    draft_eng.update_deliverable(sel["id"], edit_t, edit_c)
                    st.success("সেভ হয়েছে!")
                    st.rerun()
            with da2:
                st.download_button(
                    "📥 .MD",
                    data=edit_c.encode("utf-8"),
                    file_name=sel.get("file_name") or f"draft_{sel['id']}.md",
                    mime="text/markdown",
                    width="stretch",
                    key=f"dash_ddl_{sel['id']}",
                )
            with da3:
                if st.button("📘 FB", width="stretch", key=f"dash_dfb_{sel['id']}"):
                    res = draft_eng.publish_to_facebook(sel["id"])
                    st.info(res.get("message") or f"Status: {res.get('status')}")
            with da4:
                if st.button("✈️ TG", width="stretch", key=f"dash_dtg_{sel['id']}"):
                    res = draft_eng.send_to_telegram(sel["id"])
                    st.info(res.get("message") or f"Status: {res.get('status')}")
            with da5:
                if st.button("🗑️ মুছুন", width="stretch", key=f"dash_ddel_{sel['id']}"):
                    draft_eng.delete_deliverable(sel["id"])
                    st.rerun()

# ------------------------------------------------------------------------------
# TAB 1–3: Edge Assistant, Bookings & PDF Studio, Knowledge RAG & Alerts
# ------------------------------------------------------------------------------
if active_page == "bookings":
    render_bookings_tab(settings)

if active_page == "knowledge":
    render_knowledge_tab(settings)

if active_page == "calendar":
    render_calendar(settings)

if active_page == "ops":
    render_operations(settings)

if active_page == "voice":
    render_voice_tab(settings, db, save_env_fn=save_env_settings)
    with st.expander("Workspace overview", icon=":material/monitoring:"):
        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Videos produced", len(videos))
        k2.metric("Active AI rules", sum(1 for r in learnings if r["is_active"]))
        k3.metric("Pending suggestions", sum(1 for s in suggestions if s["status"] == "pending"))
        k4.metric("Auto-replies sent", len(interactions))
        avg_ret = sum(a["retention_percent"] for a in analytics)/len(analytics) if analytics else 0
        k5.metric("Avg retention", f"{avg_ret:.1f}%")

# ------------------------------------------------------------------------------
# TAB 2: Unified Video Studio (Cloned Voice + Viral ASS + Ken Burns + Watermark)
# ------------------------------------------------------------------------------
if active_page == "skills":
    from ui.skill_studio import render_skills
    render_skills(settings)

if active_page == "voice_render_studio":
    from ui.voice_subtitle_studio import render_voice_subtitle_render_studio
    render_voice_subtitle_render_studio(settings, save_env_fn=save_env_settings)

if active_page == "studio":
    from ui.skill_studio import studio_selector
    from ui.studio_tools import recovery, exports, quality, ai_cover, reset_fields
    recovery(settings)
    skill_key = studio_selector(settings)
    st.subheader(":material/movie: Live Autonomous Video Studio")
    st.caption(
        f"Active Pipeline: **{settings.subtitle_style.upper()} Subtitles** • "
        f"**AI Ken Burns: {settings.ai_visuals_mode}** • "
        f"**{clone_label}**"
    )

    if "research_topic" in st.session_state:
        st.session_state["studio_topic"] = st.session_state.pop("research_topic")
    custom_topic = st.text_input(
        "Topic (খালি রাখলে Topic Hunter অটোমেটিক ভাইরাল টপিক বাছাই করবে)",
        key="studio_topic", placeholder="যেমন: পাইথন অটোমেশনের ৫টি দারুণ ট্রিক",
    )

    if skill_key and custom_topic.strip():
        from modules.video_skills import selected
        match = selected(replace(settings,video_skill=skill_key),custom_topic)
        st.caption("নির্বাচিত স্কিল · "+(match.name if match else "Standard"))
    exports(settings)
    profile = st.radio("Target format", ["short","reels","long"], horizontal=True,
        format_func=lambda f: {"short":"Shorts · 9:16 · 45–60s", "reels":"Reels · 9:16 · 20–35s",
                               "long":"Long · 16:9 · 4–6 min"}[f])
    studio_fmt = "long" if profile == "long" else "short"
    transition = st.selectbox("Scene transition", ["auto","cut","dissolve","fade"],key="studio_transition",
        format_func=lambda value: {"auto":"Auto · cuts for vertical, dissolve for horizontal",
                                   "cut":"Straight cut","dissolve":"Soft dissolve","fade":"Fade through black"}[value])
    footage_only = st.checkbox("Video footage only · pause if a shot is unavailable",value=settings.footage_only,key="studio_footage_only")
    st.caption("These are editing and timing targets. Publishing destinations use your existing account settings.")
    render_only = st.checkbox("Render locally for Video Calendar · skip publishing", value=settings.dry_run, disabled=settings.dry_run)
    studio_language = st.selectbox("Script & voice language", list(dict.fromkeys([settings.content_language, "Bangla", "English"])),key="studio_language")
    studio_settings = replace(settings,content_language=studio_language,video_skill=skill_key,dry_run=settings.dry_run or render_only,
                              video_profile=profile,transition=transition,footage_only=footage_only)
    c_draft, c_auto = st.columns(2)
    with c_draft:
        draft_btn = st.button("Step 1: Generate Script Only (Edit Before Render)", icon=":material/edit_note:", width="stretch")
    with c_auto:
        auto_btn = st.button("Generate local video" if render_only else "Quick Generate & Publish Video", icon=":material/bolt:", type="primary", width="stretch")

    if draft_btn:
        from modules.ai_failover import configured_failover_providers
        from modules.video_providers import VideoBrain
        if not settings.all_gemini_keys() and not configured_failover_providers(settings):
            st.error("আগে **⚙️ Settings & Keys** ট্যাবে তোমার `Gemini API Key` সেভ করো।")
        else:
            with st.spinner("Generating editable script + YouTube SEO pack..."):
                try:
                    brain = VideoBrain(studio_settings)
                    chosen = custom_topic.strip()
                    if not chosen:
                        chosen = TopicHunter(settings, db, brain).hunt_daily_topic(studio_fmt).selected_topic
                    draft = ScriptGenerator(studio_settings, db, brain).generate(topic=chosen, video_format=studio_fmt)
                    st.session_state.pop("studio_resume",None)
                    st.session_state["studio_draft_profile"] = profile
                    reset_fields()
                    st.session_state["studio_draft_script"] = draft
                    st.session_state["ms_ed_title"] = draft.title
                    st.session_state["ms_ed_desc"] = draft.description
                    st.session_state["studio_draft_topic"] = chosen
                except Exception as exc:
                    st.exception(exc)

    if auto_btn:
        from modules.operations import Ops
        jid = Ops(studio_settings).enqueue_video(custom_topic,studio_fmt)
        st.success(f"ভিডিও #{jid} কিউতে আছে। Task Reports থেকে অগ্রগতি দেখুন।")
        st.session_state.pop("studio_last_summary",None)

    # Human-in-the-Loop Script Editor
    draft_obj: GeneratedScript | None = st.session_state.get("studio_draft_script")
    if draft_obj is not None:
        st.divider()
        st.subheader(":material/edit_document: Interactive Script Editor (Edit Before Render)")
        resume = st.session_state.get("studio_resume")
        if resume:
            st.warning(resume[1] + ". Edit the search terms and resume locally. Completed shots will be reused when compatible.")
        draft_profile = st.session_state.get("studio_draft_profile",draft_obj.format)
        st.caption(f"Draft format · {draft_profile}. Generate a new script to change the timing target.")
        seo_copy = st.session_state.get("seo_copy")
        if seo_copy and seo_copy[0] == st.session_state.get("studio_draft_topic"):
            if st.button("Apply SEO title and description to this draft"):
                st.session_state["ms_ed_title"] = seo_copy[0]
                if seo_copy[1]:
                    st.session_state["ms_ed_desc"] = seo_copy[1]
        st.session_state.setdefault("ms_ed_title",draft_obj.title)
        st.session_state.setdefault("ms_ed_desc",draft_obj.description)
        ed_title = st.text_input("Title", key="ms_ed_title")
        ed_desc = st.text_area("Description", height=70, key="ms_ed_desc")
        ed_scenes: list[ScriptScene] = []
        for idx, sc in enumerate(draft_obj.scenes):
            with st.container(border=True):
                st.markdown(f"**Scene {sc.scene_number} — {sc.section}**")
                n_txt = st.text_area("Narration", value=sc.narration, height=75, key=f"ms_n_{idx}")
                q1, q2 = st.columns(2)
                vq = q1.text_input("Visual Query (English)", value=sc.visual_query, key=f"ms_vq_{idx}")
                fq = q2.text_input("Fallback Query (English)", value=sc.fallback_query, key=f"ms_fq_{idx}")
                art = st.text_input("Art direction", value=sc.art_direction, key=f"ms_art_{idx}")
                if len(n_txt.strip())<5 or min(len(vq.strip()),len(fq.strip()))<2:
                    st.warning("বক্তব্য অন্তত ৫ অক্ষর ও সার্চ শব্দ অন্তত ২ অক্ষর দিন।")
                    continue
                ed_scenes.append(
                    ScriptScene(
                        scene_number=sc.scene_number,
                        section=sc.section,
                        narration=n_txt.strip() or sc.narration,
                        art_direction=art,
                        visual_query=vq.strip() or sc.visual_query,
                        fallback_query=fq.strip() or sc.fallback_query,
                    )
                )
        valid = len(ed_scenes)==len(draft_obj.scenes) and len(ed_title.strip())>=5 and len(ed_desc.strip())>=15
        if valid:
            from ui.skill_learning import learn_edits
            learn_edits(settings,draft_obj,ed_title,ed_desc,ed_scenes,draft_profile)
            quality(studio_settings,ed_title,ed_scenes,draft_profile)
        else:
            st.warning("সব দৃশ্য সম্পূর্ণ করুন। শিরোনাম অন্তত ৫ ও বিবরণ অন্তত ১৫ অক্ষর হওয়া প্রয়োজন।")
        eb1, eb2 = st.columns([2, 1])
        with eb1:
            if st.button("Resume locally" if resume else "Render locally" if render_only else "Render & Publish Edited Script", icon=":material/movie_creation:", type="primary", width="stretch",disabled=not valid):
                edited = GeneratedScript(
                    title=ed_title.strip() or draft_obj.title,
                    viral_titles=draft_obj.viral_titles,
                    description=ed_desc.strip() or draft_obj.description,
                    tags=draft_obj.tags,
                    hashtags=draft_obj.hashtags,
                    thumbnail_prompt=draft_obj.thumbnail_prompt,
                    hook_text=ed_scenes[0].narration if ed_scenes else draft_obj.hook_text,
                    format=draft_obj.format,
                    scenes=ed_scenes,
                )
                edited._skills = draft_obj._skills
                from modules.operations import Ops
                options = replace(studio_settings,video_profile=draft_profile,
                                  dry_run=True if resume else studio_settings.dry_run)
                jid = Ops(options).enqueue_video(st.session_state.get("studio_draft_topic",edited.title),
                        edited.format,edited,resume[0] if resume else None)
                st.success(f"ভিডিও #{jid} কিউতে আছে। Task Reports থেকে অগ্রগতি দেখুন।")
                st.session_state.pop("studio_last_summary",None)
        with eb2:
            if st.button("Discard Draft", width="stretch"):
                st.session_state.pop("studio_resume",None)
                st.session_state.pop("studio_draft_script", None)
                st.rerun()

    # Last Rendered Video + YouTube SEO Pack & 1-Click AI Thumbnail Generator
    last_sum = st.session_state.get("studio_last_summary")
    if last_sum:
        if last_sum.get("review"):
            st.warning("Saved locally for review · " + " · ".join(last_sum["review"]))
        if "quality_score" in last_sum:
            st.caption(f"Technical score {last_sum['quality_score']}/100 · See Video Calendar for the thumbnail and inspection report.")
        st.divider()
        rv_col, seo_col = st.columns([1.15, 1.0], gap="large")
        with rv_col:
            st.subheader(last_sum["title"])
            v_file = Path(last_sum["video_path"])
            if v_file.exists():
                mp4_bytes = v_file.read_bytes()
                st.video(mp4_bytes)
                st.download_button(
                    "⬇️ Download MP4",
                    data=mp4_bytes,
                    file_name=v_file.name,
                    mime="video/mp4",
                    width="stretch",
                )
        with seo_col:
            st.subheader(":material/trending_up: YouTube SEO Pack & AI Thumbnail")
            sc_obj: GeneratedScript | None = last_sum.get("script")
            if sc_obj:
                if sc_obj.viral_titles:
                    st.markdown("**🔥 Viral Title Options:**")
                    for vt in sc_obj.viral_titles:
                        st.code(vt, language=None)
                st.markdown("**📝 Description:**")
                st.text_area("Desc", value=sc_obj.description, height=90, label_visibility="collapsed")
                if sc_obj.hashtags:
                    st.code(" ".join(sc_obj.hashtags), language=None)
                if sc_obj.tags:
                    st.caption("Tags: " + ", ".join(sc_obj.tags))
                if sc_obj.thumbnail_prompt:
                    st.caption(f"Thumbnail Prompt: {sc_obj.thumbnail_prompt}")
                    if st.button("Generate AI Thumbnail PNG", icon=":material/auto_awesome:", width="stretch"):
                        with st.spinner("Generating high-CTR AI thumbnail..."):
                            img_gen = AIImageGenerator(api_key=settings.gemini_api_key)
                            t_dest = Path(last_sum["video_path"]).parent / "thumbnail.png"
                            orient = "portrait" if sc_obj.format == "short" else "landscape"
                            gen = img_gen.generate_scene_image(sc_obj.thumbnail_prompt, sc_obj.title, orient, t_dest)
                            if gen and gen.exists():
                                st.session_state["studio_last_thumb"] = gen.read_bytes()
                            else:
                                st.error("Thumbnail generation failed or rate-limited.")
                    if st.session_state.get("studio_last_thumb"):
                        st.image(st.session_state["studio_last_thumb"], width="stretch")
                        ai_cover(settings,last_sum["video_path"],st.session_state["studio_last_thumb"])
                        st.download_button(
                            "⬇️ Download Thumbnail PNG",
                            data=st.session_state["studio_last_thumb"],
                            file_name="thumbnail.png",
                            mime="image/png",
                            width="stretch",
                        )

    st.divider()
    st.subheader("Published & Rendered Videos (`video_brain.db`)")
    if videos:
        st.dataframe(pd.DataFrame(videos), width="stretch")
    else:
        st.info("এখনো কোনো ভিডিও তৈরি হয়নি। উপরের বাটনে ক্লিক করে প্রথম ভিডিও বানাও।")

# ------------------------------------------------------------------------------
# TAB 3: Dedicated Facebook Page Reels Hub (Create, Upload, Analyze, Comments)
# ------------------------------------------------------------------------------
if active_page == "fb_reels":
    st.subheader(":material/smartphone: Facebook Page Reels Hub")
    st.caption(
        "একই জায়গা থেকে 9:16 Facebook Reel তৈরি করো, সরাসরি Facebook Page-এ Reels API দিয়ে আপলোড করো, "
        "Reels অ্যানালাইজ করো এবং কমেন্ট পড়ে AI / ম্যানুয়াল রিপ্লাই দাও।"
    )

    fb_mgr = FacebookReelsManager(settings=settings, db=db, comm_db=comm_db)
    fb_sub1, fb_sub2, fb_sub3 = st.tabs(
        ["🎬 Create & Upload Reel", "📊 Analyze Page Reels", "💬 Read & Reply Comments"]
    )

    # --- Sub-tab 1: Create & Upload Facebook Reel ---
    with fb_sub1:
        r_col1, r_col2 = st.columns(2, gap="large")
        with r_col1:
            st.markdown("#### 1. AI দিয়ে নতুন 9:16 Facebook Reel বানাও")
            reel_topic = st.text_input(
                "Reel Topic",
                placeholder="যেমন: বাংলাদেশের ৫টি অজানা রহস্যময় তথ্য",
                key="fb_reel_topic_input",
            )
            if st.button("Generate 9:16 Facebook Reel", icon=":material/movie:", type="primary", width="stretch"):
                if not reel_topic.strip():
                    st.error("একটি টপিক লেখো।")
                else:
                    with st.spinner("Generating 9:16 Reel (Script + Voice + Footage + Viral Captions)..."):
                        try:
                            r_script, r_path, r_dur = fb_mgr.create_reel(reel_topic.strip())
                            st.session_state["fb_created_reel"] = {
                                "script": r_script,
                                "video_path": str(r_path),
                                "duration": r_dur,
                                "topic": reel_topic.strip(),
                            }
                            st.success(f"Reel ready ({r_dur:.1f}s): **{r_script.title}**")
                        except Exception as exc:
                            st.error(str(exc))

            created_reel = st.session_state.get("fb_created_reel")
            if created_reel and Path(created_reel["video_path"]).exists():
                r_mp4 = Path(created_reel["video_path"])
                st.video(r_mp4.read_bytes())
                sc_r = created_reel["script"]
                default_cap = f"{sc_r.title}\n\n{sc_r.description}\n\n{' '.join(sc_r.hashtags)}"
                reel_cap = st.text_area("Reel Caption & Hashtags", value=default_cap, height=110, key="fb_reel_cap_gen")
                if st.button("Publish Generated Reel to Facebook Page", icon=":material/rocket_launch:", type="primary", width="stretch"):
                    with st.spinner("Uploading Reel to Facebook Page (3-Step Reels API)..."):
                        try:
                            up_res = fb_mgr.upload_reel(
                                video_path=r_mp4,
                                caption=reel_cap,
                                topic=created_reel["topic"],
                                title=sc_r.title,
                                hook_text=sc_r.hook_text,
                            )
                            st.success(f"✅ Facebook Reel Published! Video ID: `{up_res['video_id']}`")
                        except Exception as exc:
                            st.error(f"Facebook Reel upload failed: {exc}")

        with r_col2:
            st.markdown("#### 2. তৈরি করা MP4 সরাসরি Facebook Reel হিসেবে আপলোড করো")
            up_reel_file = st.file_uploader("Upload Vertical 9:16 MP4", type=["mp4"], key="fb_direct_reel_up")
            up_reel_caption = st.text_area(
                "Caption & Hashtags",
                placeholder="তোমার Reel-এর ক্যাপশন ও #reels #bangla হ্যাশট্যাগ লেখো...",
                height=110,
                key="fb_direct_reel_cap",
            )
            if st.button("Upload MP4 to Facebook Page Reels", icon=":material/upload:", width="stretch"):
                if up_reel_file is None:
                    st.error("একটি MP4 ফাইল সিলেক্ট করো।")
                else:
                    with st.spinner("Uploading MP4 to Facebook Page Reels..."):
                        try:
                            tmp_dest = ASSETS_DIR / f"upload_{up_reel_file.name}"
                            tmp_dest.write_bytes(up_reel_file.getvalue())
                            up_res = fb_mgr.upload_reel(
                                video_path=tmp_dest,
                                caption=up_reel_caption.strip() or up_reel_file.name,
                                title=up_reel_caption.strip()[:80] or up_reel_file.name,
                            )
                            st.success(f"✅ Facebook Reel Published! Video ID: `{up_res['video_id']}`")
                        except Exception as exc:
                            st.error(f"Upload failed: {exc}")

    # --- Sub-tab 2: Analyze Facebook Page Reels ---
    with fb_sub2:
        if st.button("Fetch Live Facebook Page Reels Analytics", icon=":material/sync:", type="primary", width="stretch"):
            with st.spinner("Fetching Reels insights from Meta Graph API v21.0..."):
                try:
                    st.session_state["fb_reels_stats"] = fb_mgr.fetch_reels_analytics(limit=15)
                except Exception as exc:
                    st.error(str(exc))

        reels_stats = st.session_state.get("fb_reels_stats") or []
        if reels_stats:
            df_r = pd.DataFrame(reels_stats)
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Reels Loaded", len(reels_stats))
            m2.metric("Total Views", f"{int(df_r['views'].sum()):,}")
            m3.metric("Avg CTR %", f"{df_r['ctr_percent'].mean():.2f}%")
            m4.metric("Avg Retention %", f"{df_r['retention_percent'].mean():.1f}%")

            ch1, ch2 = st.columns(2)
            with ch1:
                st.markdown("**Views by Reel**")
                st.bar_chart(df_r, x="caption", y="views")
            with ch2:
                st.markdown("**Engagement % by Reel**")
                st.bar_chart(df_r, x="caption", y="engagement_percent")

            st.dataframe(df_r, width="stretch")
        else:
            st.info("উপরের বাটনে ক্লিক করে তোমার Facebook Page-এর লাইভ Reels পারফরম্যান্স দেখো।")

    # --- Sub-tab 3: Read & Reply to Facebook Reel Comments ---
    with fb_sub3:
        reels_stats = st.session_state.get("fb_reels_stats") or []
        reel_id_options = [f"{r['reel_id']} — {r['caption'][:50]}" for r in reels_stats]

        c_sel1, c_sel2 = st.columns([2, 1])
        with c_sel1:
            if reel_id_options:
                picked = st.selectbox("Select a Page Reel", options=reel_id_options, key="fb_cmt_reel_pick")
                target_reel_id = picked.split(" — ", 1)[0].strip()
            else:
                target_reel_id = st.text_input(
                    "Enter Facebook Reel Video ID (or fetch Reels in Analyze tab first)",
                    key="fb_cmt_reel_manual_id",
                ).strip()
        with c_sel2:
            st.write("")
            load_cmts = st.button("Load Live Comments", icon=":material/inbox:", width="stretch")

        if load_cmts:
            if not target_reel_id:
                st.error("একটি Reel সিলেক্ট করো অথবা Reel Video ID দাও।")
            else:
                with st.spinner("Reading live comments from Facebook Reel..."):
                    try:
                        st.session_state["fb_loaded_comments"] = fb_mgr.fetch_reel_comments(target_reel_id, limit=25)
                        st.session_state["fb_active_reel_id"] = target_reel_id
                    except Exception as exc:
                        st.error(str(exc))

        active_rid = st.session_state.get("fb_active_reel_id", target_reel_id)
        if active_rid:
            if st.button("AI Auto-Reply All Unreplied Comments (Bangla/Banglish/English)", icon=":material/smart_toy:", type="primary", width="stretch"):
                with st.spinner("Analyzing comments, mining suggestions & posting AI replies..."):
                    try:
                        outcomes = fb_mgr.auto_reply_reel_comments(active_rid, limit=20)
                        st.success(f"Processed {len(outcomes)} unreplied comment(s)!")
                        if outcomes:
                            st.dataframe(outcomes, width="stretch")
                        st.session_state["fb_loaded_comments"] = fb_mgr.fetch_reel_comments(active_rid, limit=25)
                    except Exception as exc:
                        st.error(str(exc))

        loaded_cmts = st.session_state.get("fb_loaded_comments") or []
        if loaded_cmts:
            st.markdown(f"**Live Comments ({len(loaded_cmts)}):**")
            for c in loaded_cmts:
                with st.container(border=True):
                    badge = "✅ Replied" if c["already_replied"] else "🟡 Unreplied"
                    st.markdown(f"**{c['author']}** • `{badge}`")
                    st.write(c["message"])
                    mr1, mr2 = st.columns([4, 1])
                    with mr1:
                        custom_rep = st.text_input(
                            "Manual reply",
                            placeholder="সরাসরি ম্যানুয়াল রিপ্লাই লিখতে চাইলে এখানে লেখো...",
                            label_visibility="collapsed",
                            key=f"fb_mrep_{c['comment_id']}",
                        )
                    with mr2:
                        if st.button("Send Reply", key=f"fb_msend_{c['comment_id']}", width="stretch"):
                            if custom_rep.strip():
                                try:
                                    fb_mgr.post_comment_reply(c["comment_id"], custom_rep.strip(), user_text=c["message"])
                                    st.success("Reply posted!")
                                    st.rerun()
                                except Exception as exc:
                                    st.error(str(exc))
        else:
            st.caption("কোনো কমেন্ট লোড হয়নি — উপরে **📥 Load Live Comments** ক্লিক করো।")

# ------------------------------------------------------------------------------
# TAB 4: Batch Queue & Project History
# ------------------------------------------------------------------------------
if active_page == "batch":
    b_col, h_col = st.columns([1.0, 1.2], gap="large")
    with b_col:
        st.subheader(":material/inventory_2: Multi-Topic Batch Queue")
        batch_fmt = st.radio("Batch Format", options=["short", "long"], horizontal=True)
        batch_text = st.text_area(
            "Topics (প্রতি লাইনে ১টি টপিক)",
            placeholder="পাইথন অটোমেশনের ৫টি ট্রিক\nবাংলাদেশের রহস্যময় ৩টি জায়গা",
            height=150,
        )
        if st.button("Start Live Batch Queue", icon=":material/rocket_launch:", type="primary", width="stretch"):
            topics_list = [ln.strip() for ln in batch_text.splitlines() if ln.strip()]
            if not topics_list:
                st.error("কমপক্ষে ১টি টপিক লেখো।")
            elif not settings.gemini_api_key:
                st.error("আগে **⚙️ Settings & Keys** ট্যাবে `Gemini API Key` সেভ করো।")
            else:
                ops = Ops(settings)
                ids = [ops.enqueue("video", topic, batch_fmt) for topic in topics_list]
                st.success(f"Queued {len(ids)} jobs. Track them in System & Jobs. IDs {ids}")

    with h_col:
        st.subheader(":material/video_library: Rendered Video History")
        runs = list_history_runs(settings.output_dir)
        if not runs:
            st.info(f"`{settings.output_dir}`-এ এখনো কোনো MP4 ফাইল নেই।")
        else:
            for run in runs[:20]:
                with st.expander(f"🎬 {run['video_path'].name} ({run['size_mb']:.1f} MB)", expanded=False):
                    mp4_b = run["video_path"].read_bytes()
                    st.video(mp4_b)
                    d1, d2, d3 = st.columns(3)
                    with d1:
                        st.download_button(
                            "MP4", data=mp4_b, file_name=run["video_path"].name, mime="video/mp4",
                            key=f"h_mp4_{run['run_id']}", width="stretch",
                        )
                    with d2:
                        if run["srt_path"]:
                            st.download_button(
                                "SRT", data=run["srt_path"].read_bytes(), file_name=run["srt_path"].name,
                                mime="application/x-subrip", key=f"h_srt_{run['run_id']}", width="stretch",
                            )
                    with d3:
                        if st.button("Delete", icon=":material/delete:", key=f"h_del_{run['run_id']}", width="stretch"):
                            shutil.rmtree(run["run_dir"], ignore_errors=True)
                            st.rerun()

# ------------------------------------------------------------------------------
# TAB 4: Persistent Voice Clone Studio (auto-used across all videos)
# ------------------------------------------------------------------------------
if active_page == "clone":
    st.subheader(":material/record_voice_over: Voice Clone Studio (Gemini Voice Replication)")
    clone_lang = voice_language()
    microphone_help()
    clone_name = st.text_input("Voice Profile Name", value="My Voice")
    vc1, vc2 = st.columns(2, gap="large")
    with vc1:
        st.markdown("#### 1. Voice Sample (10–30 sec)")
        reading_prompt(clone_lang)
        src_mic = record_voice("master_clone_src_mic_" + clone_lang)
        src_up = st.file_uploader("Or Upload Sample", type=["wav", "mp3", "m4a", "ogg", "webm"], key="master_clone_src_up_" + clone_lang)
    with vc2:
        st.markdown("#### 2. Consent Audio (5–20 sec)")
        reading_prompt(clone_lang, consent=True)
        con_mic = record_voice("master_clone_con_mic_" + clone_lang,consent=True)
        con_up = st.file_uploader("Or Upload Consent", type=["wav", "mp3", "m4a", "ogg", "webm"], key="master_clone_con_up_" + clone_lang)

    use_bn = st.checkbox("ভিডিওর ডিফল্ট স্ক্রিপ্ট ও ভয়েসওভারের ভাষা বাংলা করুন", value=True) if clone_lang=="bn" else False
    if st.button("Create & Save Cloned Voice (Set as Default)", icon=":material/mic:", type="primary", width="stretch"):
        s_file = src_up or src_mic
        c_file = con_up or con_mic
        if not settings.gemini_api_key:
            st.error("আগে **⚙️ Settings & Keys** ট্যাবে `Gemini API Key` সেভ করো।")
        elif s_file is None or c_file is None:
            st.error("Voice Sample এবং Consent Audio দুটোই দিতে হবে।")
        else:
            with st.spinner("Creating persistent cloned voice on Gemini..."):
                try:
                    prof = voice_manager.create_cloned_voice(
                        api_key=settings.gemini_api_key,
                        display_name=clone_name.strip() or "My Voice",
                        source_audio_bytes=s_file.getvalue(),
                        source_filename=getattr(s_file, "name", "source.wav"),
                        consent_audio_bytes=c_file.getvalue(),
                        consent_filename=getattr(c_file, "name", "consent.wav"),
                        set_as_default=True,
                    )
                    updates = {"USE_CLONED_VOICE": "true"}
                    if use_bn:
                        updates["CONTENT_LANGUAGE"] = "Bangla"
                    save_env_settings(updates)
                    st.success(f"Cloned voice '{prof.name}' saved & activated! (`{prof.voice_id}`)")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Voice cloning failed: {exc}")

    st.divider()
    saved_clones = voice_manager.list_profiles()
    if saved_clones:
        st.subheader("Saved Cloned Voices")
        preview_txt = st.text_input("Preview Text", value="নমস্কার! এটি আমার ক্লোন করা ভয়েস দিয়ে তৈরি ভিডিওর ভয়েসওভার।")
        for prof in saved_clones:
            with st.container(border=True):
                p1, p2, p3, p4 = st.columns([2.5, 1.0, 1.0, 0.9])
                with p1:
                    badge = " ✅ **Default**" if prof.is_default else ""
                    st.markdown(f"**{prof.name}**{badge}")
                    st.caption(f"ID: `{prof.voice_id}`")
                with p2:
                    if st.button("Test", icon=":material/volume_up:", key=f"m_test_{prof.voice_id}", width="stretch"):
                        vg = VoiceoverGenerator(settings.gemini_api_key, provider="cloned", cloned_voice_id=prof.voice_id)
                        with tempfile.TemporaryDirectory() as tmp:
                            out_a, _ = vg.synthesize(preview_txt, Path(tmp) / "prev")
                            st.session_state[f"m_prev_{prof.voice_id}"] = out_a.read_bytes()
                with p3:
                    if not prof.is_default and st.button("Set Default", key=f"m_def_{prof.voice_id}", width="stretch"):
                        voice_manager.set_default(prof.voice_id)
                        st.rerun()
                with p4:
                    if st.button("Delete", key=f"m_del_{prof.voice_id}", width="stretch"):
                        voice_manager.delete_profile(prof.voice_id, api_key=settings.gemini_api_key)
                        st.rerun()
                if st.session_state.get(f"m_prev_{prof.voice_id}"):
                    st.audio(st.session_state[f"m_prev_{prof.voice_id}"], format="audio/wav")

# ------------------------------------------------------------------------------
# TAB 5: Analytics & Self-Learning AI Brain
# ------------------------------------------------------------------------------
if active_page == "analytics":
    st.subheader(":material/insights: Live Analytics & Self-Learning Brain")
    a1, a2 = st.columns(2)
    with a1:
        if st.button("Sync Live YT & FB Analytics Now", icon=":material/sync:", width="stretch"):
            with st.spinner("Syncing 7-day analytics..."):
                try:
                    synced = AnalyticsFetcher(settings, db).sync_recent_videos(days=7)
                    st.success(f"Synced {synced} snapshot(s).")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Analytics sync failed: {exc}")
    with a2:
        if st.button("Run Self-Learning Audit Now", icon=":material/psychology:", type="primary", width="stretch"):
            if not settings.gemini_api_key:
                st.error("আগে **⚙️ Settings & Keys** ট্যাবে `Gemini API Key` সেভ করো।")
            else:
                with st.spinner("Running Gemini WIN/FAIL root-cause audit..."):
                    try:
                        brain = GeminiBrain(settings.gemini_api_key, settings.gemini_model, db_path=settings.db_path)
                        created = FeedbackLoop(settings, db, brain).run(min_age_hours=24)
                        st.success(f"Created {len(created)} new AI learning rule(s).")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Audit failed: {exc}")

    if analytics:
        df_a = pd.DataFrame(analytics)
        g1, g2, g3 = st.columns(3)
        g1.bar_chart(df_a, x="title", y="views")
        g2.bar_chart(df_a, x="title", y="ctr")
        g3.bar_chart(df_a, x="title", y="retention_percent")
        st.dataframe(df_a, width="stretch")
    else:
        st.info("কোনো অ্যানালিটিক্স ডেটা এখনো নেই।")

    st.divider()
    st.subheader(":material/psychology: Active Self-Learning Rules (`ai_learnings`)")
    if not learnings:
        st.caption("এখনো কোনো AI লার্নিং রুল তৈরি হয়নি।")
    else:
        for row in learnings:
            with st.container(border=True):
                lc1, lc2 = st.columns([4.5, 1.0])
                with lc1:
                    icon = "🟢" if row["performance_tag"] == "WIN" else "🔴"
                    st.markdown(f"{icon} **[{row['performance_tag']}]** {row['actionable_rule']}")
                    st.caption(f"Root cause: {row['root_cause']} | Video ID: {row['video_id']}")
                with lc2:
                    active_now = bool(row["is_active"])
                    toggled = st.toggle("Active", value=active_now, key=f"learn_toggle_{row['id']}")
                    if toggled != active_now:
                        db.set_learning_active(row["id"], toggled)
                        st.rerun()

# ------------------------------------------------------------------------------
# TAB 6: Viewer Suggestions, Auto-Replies & Live Logs
# ------------------------------------------------------------------------------
if active_page == "community":
    st.subheader(":material/forum: Live YouTube Comments, Viewer Suggestions & System Logs")
    if st.button("Poll Live YouTube Comments & Mine Suggestions Now", icon=":material/chat:", width="stretch"):
        if not settings.gemini_api_key:
            st.error("আগে **⚙️ Settings & Keys** ট্যাবে `Gemini API Key` সেভ করো।")
        else:
            with st.spinner("Polling YouTube comments..."):
                try:
                    polled = YouTubeCommentPoller(settings=settings, db=comm_db).poll_and_reply(max_results=20)
                    st.success(f"Processed {len(polled)} YouTube comment(s).")
                    st.rerun()
                except Exception as exc:
                    st.error(f"YouTube poll failed: {exc}")

    if suggestions:
        for sug in suggestions:
            with st.container(border=True):
                sc1, sc2, sc3 = st.columns([3.5, 1.2, 1.0])
                with sc1:
                    st.markdown(f"**[{sug['priority_score']}] {sug['extracted_topic']}**")
                    st.caption(f"{sug['platform'].title()} • \"{sug['raw_comment']}\"")
                with sc2:
                    st.markdown(f"Status: `{sug['status']}`")
                with sc3:
                    if sug["status"] == "pending" and st.button("Reject", key=f"rej_{sug['id']}", width="stretch"):
                        db.update_suggestion_status(sug["id"], "rejected")
                        st.rerun()
    else:
        st.info("এখনো কোনো দর্শক সাজেশন ক্যাপচার হয়নি।")

    st.divider()
    col_int, col_log = st.columns([1.15, 1.0], gap="large")
    with col_int:
        st.subheader("Auto-Reply History")
        if interactions:
            st.dataframe(pd.DataFrame(interactions), width="stretch")
        else:
            st.caption("এখনো কোনো অটো-রিপ্লাই লগ হয়নি।")
    with col_log:
        st.subheader("Live System Logs")
        if settings.log_file.exists():
            lines = settings.log_file.read_text(encoding="utf-8", errors="replace").splitlines()
            st.code("\n".join(lines[-80:]), language=None)

# ------------------------------------------------------------------------------
# DEDICATED PAGE: AI Engines, Grok, Free Open APIs & Zero-Rate-Limit In-House AI
# ------------------------------------------------------------------------------
if active_page == "ai_engines":
    st.subheader(":material/neurology: AI Engines, Grok, Free APIs & In-House AI (Zero Rate Limit)")
    st.caption("এখান থেকে ১ ক্লিকে Gemini বদলে In-House Ollama (জিরো রেট লিমিট), xAI Grok, অথবা ফ্রি Groq / OpenRouter / Cerebras / Mistral / Hugging Face চালু করুন।")

    _prov_opts = ["gemini", "inhouse_ollama", "grok", "groq", "openrouter", "cerebras", "mistral", "huggingface"]
    _prov_labels = {
        "gemini": "Gemini (Google)",
        "inhouse_ollama": "In-House AI — Ollama (Zero Rate Limit, 100% Free)",
        "grok": "xAI Grok (console.x.ai)",
        "groq": "Groq Free (Llama 3.3 70B — Ultra Fast)",
        "openrouter": "OpenRouter Free (Free Open Models)",
        "cerebras": "Cerebras Free (Llama 3.3 70B)",
        "mistral": "Mistral Free (mistral-small-latest)",
        "huggingface": "Hugging Face Free (Qwen 2.5 72B)",
    }

    with st.form("ai_engines_dedicated_form"):
        ae_primary = st.selectbox(
            "Primary AI Engine (প্রথম পছন্দ)",
            options=_prov_opts,
            index=_prov_opts.index(settings.ai_primary_provider) if settings.ai_primary_provider in _prov_opts else 0,
            format_func=lambda k: _prov_labels.get(k, k),
        )
        st.divider()
        _gem_count = len(settings.all_gemini_keys())
        st.markdown(f"#### 🔑 Multi-Key Gemini Auto-Rotation (বর্তমানে সক্রিয়: {_gem_count}টি Key)")
        st.caption("১টির রেট লিমিট (429) শেষ হলেই স্বয়ংক্রিয়ভাবে পরের Gemini Key-তে সুইচ করবে। কমা (,) দিয়ে আলাদা করে একাধিক ব্যাকআপ Key বসান।")
        ae_gemini_keys = st.text_input(
            "Backup Gemini API Keys (কমা দিয়ে একাধিক Key দিন)",
            value=settings.gemini_api_keys,
            type="password",
            placeholder="AIzaSyKey2,AIzaSyKey3,AIzaSyKey4",
        )
        st.divider()
        st.markdown("#### 🏠 In-House Local AI — Ollama (জিরো রেট লিমিট, সম্পূর্ণ ফ্রি)")
        ih1, ih2, ih3 = st.columns([1.2, 1.4, 1.2])
        with ih1:
            ae_inhouse_on = st.checkbox("Enable In-House Ollama AI", value=settings.inhouse_llm_enabled)
        with ih2:
            ae_inhouse_url = st.text_input("Ollama Base URL", value=settings.inhouse_llm_url, placeholder="http://127.0.0.1:11434/v1")
        with ih3:
            ae_inhouse_model = st.text_input("Ollama Model", value=settings.inhouse_llm_model, placeholder="qwen2.5:7b")

        st.divider()
        st.markdown("#### ⚡ OpenAI, Claude, DeepSeek, Grok, Free Open APIs & Custom Provider")
        c1, c2 = st.columns(2)
        with c1:
            ae_openai_key = st.text_input("OpenAI API Key (platform.openai.com)", value=settings.openai_api_key, type="password")
            ae_openai_model = st.text_input("OpenAI Model", value=settings.openai_model)
            ae_anthropic_key = st.text_input("Anthropic Claude API Key (console.anthropic.com)", value=settings.anthropic_api_key, type="password")
            ae_anthropic_model = st.text_input("Claude Model", value=settings.anthropic_model)
            ae_deepseek_key = st.text_input("DeepSeek API Key (platform.deepseek.com)", value=settings.deepseek_api_key, type="password")
            ae_grok_key = st.text_input("xAI Grok API Key (console.x.ai)", value=settings.grok_api_key, type="password")
            ae_grok_model = st.text_input("Grok Model", value=settings.grok_model)
            ae_groq_key = st.text_input("Groq Free API Key (console.groq.com)", value=settings.groq_api_key, type="password")
            ae_groq_model = st.text_input("Groq Model", value=settings.groq_model)
        with c2:
            ae_or_key = st.text_input("OpenRouter Free API Key (openrouter.ai)", value=settings.openrouter_api_key, type="password")
            ae_or_model = st.text_input("OpenRouter Model", value=settings.openrouter_model)
            ae_cer_key = st.text_input("Cerebras Free API Key (cloud.cerebras.ai)", value=settings.cerebras_api_key, type="password")
            ae_mis_key = st.text_input("Mistral Free API Key (console.mistral.ai)", value=settings.mistral_api_key, type="password")
            ae_hf_key = st.text_input("Hugging Face Free Token (huggingface.co)", value=settings.hf_api_key, type="password")
            ae_custom_url = st.text_input("Custom OpenAI-Compatible Base URL", value=settings.custom_llm_url, placeholder="https://api.example.com/v1")
            ae_custom_model = st.text_input("Custom Model Name", value=settings.custom_llm_model)
            ae_custom_key = st.text_input("Custom Provider API Key", value=settings.custom_llm_key, type="password")
            ae_daily_bud = st.number_input("Daily AI Spend Cap (USD)", min_value=0.5, max_value=1000.0, value=float(settings.ai_daily_budget_usd))
            ae_monthly_bud = st.number_input("Monthly AI Spend Cap (USD)", min_value=1.0, max_value=10000.0, value=float(settings.ai_monthly_budget_usd))

        if st.form_submit_button("💾 Save AI Engine Settings", type="primary", width="stretch"):
            save_env_settings({
                "AI_PRIMARY_PROVIDER": ae_primary,
                "GEMINI_API_KEYS": ",".join(k.strip() for k in ae_gemini_keys.replace("\n", ",").split(",") if k.strip()),
                "OPENAI_API_KEY": ae_openai_key.strip(),
                "OPENAI_MODEL": ae_openai_model.strip() or "gpt-4o-mini",
                "ANTHROPIC_API_KEY": ae_anthropic_key.strip(),
                "ANTHROPIC_MODEL": ae_anthropic_model.strip() or "claude-3-5-haiku-latest",
                "DEEPSEEK_API_KEY": ae_deepseek_key.strip(),
                "CUSTOM_LLM_URL": ae_custom_url.strip().rstrip("/"),
                "CUSTOM_LLM_MODEL": ae_custom_model.strip(),
                "CUSTOM_LLM_KEY": ae_custom_key.strip(),
                "AI_DAILY_BUDGET_USD": str(float(ae_daily_bud)),
                "AI_MONTHLY_BUDGET_USD": str(float(ae_monthly_bud)),
                "INHOUSE_LLM_ENABLED": "true" if ae_inhouse_on else "false",
                "INHOUSE_LLM_URL": ae_inhouse_url.strip().rstrip("/") or "http://127.0.0.1:11434/v1",
                "INHOUSE_LLM_MODEL": ae_inhouse_model.strip() or "qwen2.5:7b",
                "GROK_API_KEY": ae_grok_key.strip(),
                "GROK_MODEL": ae_grok_model.strip() or "grok-3-mini",
                "GROQ_API_KEY": ae_groq_key.strip(),
                "GROQ_MODEL": ae_groq_model.strip() or "llama-3.3-70b-versatile",
                "OPENROUTER_API_KEY": ae_or_key.strip(),
                "OPENROUTER_MODEL": ae_or_model.strip() or "meta-llama/llama-3.3-70b-instruct:free",
                "CEREBRAS_API_KEY": ae_cer_key.strip(),
                "MISTRAL_API_KEY": ae_mis_key.strip(),
                "HF_API_KEY": ae_hf_key.strip(),
            })
            st.success(f"সেভ হয়েছে! এখন সক্রিয় Primary AI Engine: **{_prov_labels.get(ae_primary, ae_primary)}**")
            st.rerun()

    if st.button("⚡ লাইভ টেস্ট করুন (Active Failover / In-House AI)", key="test_ai_engine_btn"):
        from config.settings import live_settings
        from modules.ai_failover import MultiProviderFailoverEngine, configured_failover_providers
        fresh_cfg = live_settings()
        provs = configured_failover_providers(fresh_cfg)
        if not provs:
            st.warning("কোনো Failover বা In-House AI সেভ করা নেই। আগে উপরে API Key দিয়ে বা Ollama টিক দিয়ে **Save AI Engine Settings** চাপুন।")
        else:
            eng = MultiProviderFailoverEngine(fresh_cfg)
            for spec in provs:
                with st.spinner(f"টেস্ট হচ্ছে: {spec.label}..."):
                    try:
                        reply = eng._call_provider(
                            spec,
                            "You are Edge Assistant. Reply in one short natural Bangladeshi Bangla sentence.",
                            "হ্যালো, এক বাক্যে বাংলায় নিজের পরিচয় দাও।",
                            [],
                            {},
                        )
                        st.success(f"✅ {spec.label}: {reply}")
                    except Exception as exc:
                        st.error(f"❌ {spec.label} ব্যর্থ: {str(exc)[:220]}")

# ------------------------------------------------------------------------------
# TAB 7: 100% Visual Settings + 1-Click YouTube OAuth Login
# ------------------------------------------------------------------------------
if active_page == "settings":
    st.subheader(":material/settings: All-in-One Visual Settings & YouTube Connect Hub")

    from ui.integration_health import render_health
    render_health(settings)

    # All-in-One YouTube Connect Hub (Handle Resolve, Direct Client ID/Secret, Web & Local OAuth, Preview, Multi-Channel)
    render_youtube_connect_hub(settings, save_env_fn=save_env_settings)

    with st.form("master_settings_form"):
        st.markdown("#### 1. AI Brain, Niche & Voice")
        s1, s2 = st.columns(2)
        with s1:
            f_gemini_key = st.text_input("Gemini API Key *", value=settings.gemini_api_key, type="password")
            f_gemini_keys = st.text_input(
                "Backup Gemini API Keys (Auto-Rotation, কমা দিয়ে একাধিক দিন)",
                value=settings.gemini_api_keys,
                type="password",
                placeholder="AIzaSyKey2,AIzaSyKey3",
            )
            model_opts = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash"]
            m_idx = model_opts.index(settings.gemini_model) if settings.gemini_model in model_opts else 0
            f_gemini_model = st.selectbox("Gemini Model", options=model_opts, index=m_idx)
            f_niche = st.text_input("Channel / Page Niche", value=settings.channel_niche)
            f_use_clone = st.checkbox("Auto-use Saved Cloned Voice in All Videos", value=settings.use_cloned_voice and bool(default_clone), disabled=not default_clone)
            if not default_clone:
                st.caption("ক্লোন প্রোফাইল সেভ করার পরে এই অপশনটি চালু করা যাবে।")
        with s2:
            lang_opts = ["Bangla", "English"]
            l_idx = lang_opts.index(settings.content_language) if settings.content_language in lang_opts else 0
            f_language = st.selectbox("Content Language", options=lang_opts, index=l_idx)
            reg_opts = ["BD", "IN", "US", "GB"]
            r_idx = reg_opts.index(settings.trend_region) if settings.trend_region in reg_opts else 0
            f_region = st.selectbox("Trend Region", options=reg_opts, index=r_idx)
            voice_opts = [
                "bn-BD-NabanitaNeural",
                "bn-BD-PradeepNeural",
                "bn-IN-TanishaaNeural",
                "en-US-AndrewNeural",
                "en-US-AriaNeural",
            ]
            cur_voice = os.getenv("BANGLA_TTS_VOICE", settings.tts_voice)
            v_idx = voice_opts.index(cur_voice) if cur_voice in voice_opts else 0
            f_tts_voice = st.selectbox("Fallback / Assistant Voice", options=voice_opts, index=v_idx)

        st.divider()
        st.markdown("#### 1B. Multi-API Auto-Failover (Grok + Free Open APIs + Zero-Rate-Limit In-House AI)")
        st.caption("Gemini-র রেট লিমিট শেষ হলে বা এরর হলে সিস্টেম স্বয়ংক্রিয়ভাবে নিচের সক্রিয় API অথবা লোকাল In-House AI (Ollama)-এ সুইচ করবে এবং আপনাকে বাংলায় জানিয়ে দেবে।")
        _prov_opts = ["gemini", "inhouse_ollama", "grok", "groq", "openrouter", "cerebras", "mistral", "huggingface"]
        f_primary_ai = st.selectbox(
            "Primary AI Engine",
            options=_prov_opts,
            index=_prov_opts.index(settings.ai_primary_provider) if settings.ai_primary_provider in _prov_opts else 0,
            help="ডিফল্ট: gemini (রেট লিমিট হলে অটো-সুইচ)। জিরো-রেট-লিমিট লোকাল AI প্রথম পছন্দ করতে 'inhouse_ollama' বেছে নিন।",
        )
        fa1, fa2 = st.columns(2)
        with fa1:
            f_grok_key = st.text_input("xAI Grok API Key (console.x.ai)", value=settings.grok_api_key, type="password")
            f_grok_model = st.text_input("Grok Model", value=settings.grok_model)
            f_groq_key = st.text_input("Groq Free API Key (console.groq.com)", value=settings.groq_api_key, type="password")
            f_groq_model = st.text_input("Groq Free Model", value=settings.groq_model)
            f_or_key = st.text_input("OpenRouter Free API Key (openrouter.ai)", value=settings.openrouter_api_key, type="password")
            f_or_model = st.text_input("OpenRouter Free Model", value=settings.openrouter_model)
        with fa2:
            f_cer_key = st.text_input("Cerebras Free API Key (cloud.cerebras.ai)", value=settings.cerebras_api_key, type="password")
            f_mis_key = st.text_input("Mistral Free API Key (console.mistral.ai)", value=settings.mistral_api_key, type="password")
            f_hf_key = st.text_input("Hugging Face Free Token (huggingface.co)", value=settings.hf_api_key, type="password")
            f_inhouse_on = st.checkbox(
                "Enable In-House Local AI — Ollama (ZERO Rate Limit, 100% Private)",
                value=settings.inhouse_llm_enabled,
                help="Hostvra VPS-এ `bash deploy/install_inhouse_ai.sh` চালালেই জিরো রেট লিমিট লোকাল AI চালু হয়ে যাবে।",
            )
            f_inhouse_url = st.text_input("In-House Ollama Base URL", value=settings.inhouse_llm_url, placeholder="http://127.0.0.1:11434/v1")
            f_inhouse_model = st.text_input("In-House Ollama Model", value=settings.inhouse_llm_model, placeholder="qwen2.5:7b")

        st.divider()
        st.markdown("#### 2. Visual Quality, Stock Media, BGM & Watermark")
        s3, s4 = st.columns(2)
        with s3:
            f_pixabay = st.text_input("Pixabay API Key", value=settings.pixabay_api_key, type="password")
            f_pixabay_keys = st.text_input(
                "Backup Pixabay API Keys", value=settings.pixabay_api_keys, type="password",
                help="অনুমোদিত অতিরিক্ত কী কমা দিয়ে লিখুন। একটি কী সীমায় পৌঁছালে পরেরটি ব্যবহার হবে।")
            f_pexels = st.text_input("Pexels API Key (Optional)", value=settings.pexels_api_key, type="password")
            f_unsplash = st.text_input(
                "Unsplash Access Key (Free HD Photos + Ken Burns)",
                value=settings.unsplash_access_key,
                type="password",
                help="unsplash.com/developers থেকে ফ্রি Access Key নিন — অটো Ken Burns ভিডিও ক্লিপ তৈরি হবে।",
            )
            f_freesound = st.text_input(
                "Freesound API Key (Free BGM & SFX)",
                value=settings.freesound_api_key,
                type="password",
                help="freesound.org/apiv2/ থেকে ফ্রি API Key নিন — লোকাল BGM না থাকলে অটো ফ্রি ব্যাকগ্রাউন্ড মিউজিক নামাবে।",
            )
            f_sub_style = st.selectbox(
                "Subtitle Style",
                options=["viral", "classic"],
                index=0 if settings.subtitle_style == "viral" else 1,
                format_func=lambda x: "Viral Word-by-Word ASS (Reels/Hormozi)" if x == "viral" else "Classic Bottom SRT",
            )
            f_ai_vis = st.selectbox(
                "AI Image + Ken Burns Mode",
                options=["fallback", "always", "off"],
                index=["fallback", "always", "off"].index(settings.ai_visuals_mode)
                if settings.ai_visuals_mode in ("fallback", "always", "off")
                else 0,
            )
        with s4:
            bgm_upload = st.file_uploader("Upload Background Music (MP3/WAV)", type=["mp3", "wav", "m4a"])
            wm_upload = st.file_uploader("Upload Channel Logo / Watermark (PNG/JPG)", type=["png", "jpg", "jpeg", "webp"])
            f_enable_wikimedia = st.checkbox(
                "Enable Wikimedia Commons (Free, No API Key)",
                value=settings.enable_wikimedia_commons,
                help="ডকুমেন্টারি, নিউজ ও শিক্ষামূলক ভিডিওর জন্য ফ্রি পাবলিক-ডোমেইন ছবি।",
            )
            f_enable_openverse = st.checkbox(
                "Enable Openverse CC Media (Free, No API Key)",
                value=settings.enable_openverse,
                help="Creative Commons ফ্রি HD ছবি ও অডিও ব্যাকআপ।",
            )
            f_sub_pos = st.selectbox("Subtitle Position", options=["bottom", "center"], index=0 if settings.subtitle_position == "bottom" else 1)
            f_sub_color = st.selectbox(
                "Active Word Highlight Color",
                options=["yellow", "cyan", "green", "white"],
                index=["yellow", "cyan", "green", "white"].index(settings.subtitle_highlight_color)
                if settings.subtitle_highlight_color in ("yellow", "cyan", "green", "white")
                else 0,
            )

        st.divider()
        st.markdown("#### 3. YouTube & Facebook Credentials")
        s5, s6 = st.columns(2)
        with s5:
            f_yt_key = st.text_input("YouTube Data API v3 Key", value=settings.youtube_api_key, type="password")
            f_yt_ch = st.text_input("YouTube Channel ID (UC...)", value=settings.youtube_channel_id)
            yt_secret_up = st.file_uploader("Upload `youtube_client_secrets.json` (for 1-Click OAuth)", type=["json"])
            yt_token_up = st.file_uploader("Or Upload Existing `yt_token.json`", type=["json"])
        with s6:
            f_fb_page = st.text_input("Facebook Page ID", value=settings.fb_page_id)
            f_fb_token = st.text_input("Facebook Page Access Token", value=settings.fb_page_access_token, type="password")
            f_meta_verify = st.text_input("Meta Webhook Verify Token", value=settings.meta_webhook_verify_token,
                type="password", help="Meta Developers-এ /webhook যাচাই করতে একই টোকেন ব্যবহার করুন।")
            f_meta_secret = st.text_input("Meta App Secret (Optional)", value=settings.meta_app_secret, type="password")

        st.markdown("##### ToLet24 Facebook Page Assistant (Edge API v1 — Real-Time Rental Search)")
        t1, t2 = st.columns(2)
        with t1:
            f_t24_enabled = st.checkbox(
                "Enable Official ToLet24 Facebook Page Assistant (DMs & Comments)",
                value=settings.tolet24_fb_assistant,
                help="চালু থাকলে Facebook Page-এর সব DM ও কমেন্টে ToLet24 Edge API v1 (searchListings, getListingById, getSiteKnowledge, listAreas) দিয়ে রিয়েল-টাইম উত্তর দেবে।",
            )
            f_t24_base = st.text_input("ToLet24 Edge API Base URL", value=settings.tolet24_api_base, placeholder="http://localhost:4000")
            f_t24_key = st.text_input("ToLet24 X-API-Key", value=settings.tolet24_api_key, type="password")
            f_t24_whsec = st.text_input("ToLet24 Webhook HMAC Secret", value=settings.tolet24_webhook_secret, type="password")
        with t2:
            f_t24_env = st.selectbox(
                "ToLet24 Listing URL Mode (env)",
                options=["production", "local"],
                index=0 if settings.tolet24_env != "local" else 1,
                help="production -> https://tolet24.com/tolet/<id> | local -> https://tolet24.test/tolet/<id>",
            )
            f_t24_search = st.text_input(
                "ToLet24 searchListings URL Override (Optional)",
                value=settings.tolet24_search_url,
                placeholder="Default: <BASE_URL>/api/v1/listings/search",
            )
            f_t24_know = st.text_input(
                "ToLet24 getSiteKnowledge URL Override (Optional)",
                value=settings.tolet24_knowledge_url,
                placeholder="Default: <BASE_URL>/api/v1/knowledge",
            )

        st.divider()
        st.markdown("#### 4. Instagram Reels, TikTok & WhatsApp Business Cloud API")
        s_ig, s_wa = st.columns(2)
        with s_ig:
            f_ig_id = st.text_input("Instagram Business Account ID", value=settings.ig_business_account_id)
            f_tt_token = st.text_input("TikTok OAuth Access Token", value=settings.tiktok_access_token, type="password")
            f_pub_url = st.text_input(
                "Public HTTPS Domain (Hostvra, for IG Reels)",
                value=settings.public_base_url,
                placeholder="https://yourdomain.com",
            )
        with s_wa:
            f_wa_phone_id = st.text_input("WhatsApp Phone Number ID", value=settings.whatsapp_phone_number_id)
            f_wa_token = st.text_input("WhatsApp Cloud API Access Token", value=settings.whatsapp_access_token, type="password")
            f_wa_broadcast = st.text_input(
                "WhatsApp Auto-Send Receiver Phone (with country code)",
                value=settings.whatsapp_broadcast_to,
                placeholder="8801XXXXXXXXX",
            )
            f_wa_verify = st.text_input("WhatsApp Webhook Verify Token", value=settings.whatsapp_verify_token)

        st.divider()
        st.markdown("#### 5. Telegram & Anti-Spam")
        s7, s8 = st.columns(2)
        with s7:
            f_tg_token = st.text_input("Telegram Bot Token (Optional)", value=os.getenv("TELEGRAM_BOT_TOKEN", ""), type="password")
            f_tg_chat = st.text_input("Telegram Chat / Channel ID", value=os.getenv("TELEGRAM_CHAT_ID", ""))
        with s8:
            f_delay_min = st.number_input("Min Reply Delay (sec)", min_value=5, max_value=120, value=settings.reply_delay_min_sec)
            f_delay_max = st.number_input("Max Reply Delay (sec)", min_value=10, max_value=180, value=max(settings.reply_delay_max_sec, settings.reply_delay_min_sec))

        st.markdown("#### Voice Assistant · Optional fallback")
        st.caption("Only the current request is forwarded when Gemini fails. Leave the transcription model blank to keep audio off the fallback service. No tools or account data are attached.")
        fallback_url = st.text_input("Trusted compatible base URL (ends in /v1)",value=settings.voice_fallback_url)
        fallback_model = st.text_input("Fallback chat model",value=settings.voice_fallback_model)
        fallback_key = st.text_input("Fallback API key",value=settings.voice_fallback_key,type="password")
        fallback_stt = st.text_input("Optional audio transcription model",value=settings.voice_fallback_stt)
        allow_no_vg = st.checkbox(
            "কণ্ঠ সুরক্ষা (Speaker ONNX) ছাড়াই লাইভ মোড অনুমোদন করুন (Admin Password সক্রিয়)",
            value=os.getenv("ALLOW_LIVE_WITHOUT_VOICE_GUARD", "").strip().lower() in ("1", "true", "yes", "on"),
            help="Admin Password চালু থাকলে স্পিকার ONNX মডেল ছাড়াই লাইভ Facebook অটো-রিপ্লাই ও পাবলিশিং চালু করা যাবে।",
        )
        ready = settings.live_ready() or (allow_no_vg and not os.getenv("LOCAL_SKIP_AUTH", "").strip().lower() in ("1", "true", "yes"))
        if not ready:
            st.warning("লাইভ প্রকাশ বন্ধ। অ্যাডমিন লগইন ও কণ্ঠ সুরক্ষা সেটআপ করুন (অথবা উপরের অপশনটি টিক দিন)।")
        dry_mode = st.checkbox("Dry run — skip external publishing and replies", value=settings.dry_run, disabled=not ready)
        if st.form_submit_button("Save All Settings", icon=":material/save:", type="primary", width="stretch"):
            updates: dict[str, str] = {
                "ALLOW_LIVE_WITHOUT_VOICE_GUARD": "true" if allow_no_vg else "false",
                "VOICE_FALLBACK_URL": fallback_url,
                "VOICE_FALLBACK_MODEL": fallback_model,
                "VOICE_FALLBACK_KEY": fallback_key,
                "VOICE_FALLBACK_STT": fallback_stt,
                "DRY_RUN": str(dry_mode or not ready).lower(),
                "GEMINI_API_KEY": f_gemini_key,
                "GEMINI_API_KEYS": ",".join(k.strip() for k in f_gemini_keys.replace("\n", ",").split(",") if k.strip()),
                "GEMINI_MODEL": f_gemini_model,
                "AI_PRIMARY_PROVIDER": f_primary_ai,
                "GROK_API_KEY": f_grok_key.strip(),
                "GROK_MODEL": f_grok_model.strip() or "grok-3-mini",
                "GROQ_API_KEY": f_groq_key.strip(),
                "GROQ_MODEL": f_groq_model.strip() or "llama-3.3-70b-versatile",
                "OPENROUTER_API_KEY": f_or_key.strip(),
                "OPENROUTER_MODEL": f_or_model.strip() or "meta-llama/llama-3.3-70b-instruct:free",
                "CEREBRAS_API_KEY": f_cer_key.strip(),
                "MISTRAL_API_KEY": f_mis_key.strip(),
                "HF_API_KEY": f_hf_key.strip(),
                "INHOUSE_LLM_ENABLED": "true" if f_inhouse_on else "false",
                "INHOUSE_LLM_URL": f_inhouse_url.strip().rstrip("/") or "http://127.0.0.1:11434/v1",
                "INHOUSE_LLM_MODEL": f_inhouse_model.strip() or "qwen2.5:7b",
                "CHANNEL_NICHE": f_niche,
                "CONTENT_LANGUAGE": f_language,
                "TREND_REGION": f_region,
                "TTS_VOICE": f_tts_voice,
                "BANGLA_TTS_VOICE": f_tts_voice,
                "USE_CLONED_VOICE": "true" if f_use_clone and default_clone else "false",
                "PIXABAY_API_KEY": f_pixabay.strip(),
                "PIXABAY_API_KEYS": f_pixabay_keys.strip(),
                "PEXELS_API_KEY": f_pexels,
                "UNSPLASH_ACCESS_KEY": f_unsplash,
                "FREESOUND_API_KEY": f_freesound,
                "ENABLE_WIKIMEDIA_COMMONS": "true" if f_enable_wikimedia else "false",
                "ENABLE_OPENVERSE": "true" if f_enable_openverse else "false",
                "SUBTITLE_STYLE": f_sub_style,
                "SUBTITLE_POSITION": f_sub_pos,
                "SUBTITLE_HIGHLIGHT_COLOR": f_sub_color,
                "AI_VISUALS_MODE": f_ai_vis,
                "YOUTUBE_API_KEY": f_yt_key,
                "YOUTUBE_CHANNEL_ID": f_yt_ch,
                "FB_PAGE_ID": f_fb_page,
                "FB_PAGE_ACCESS_TOKEN": f_fb_token,
                "TOLET24_FB_ASSISTANT": "true" if f_t24_enabled else "false",
                "TOLET24_API_BASE": f_t24_base.strip().rstrip("/"),
                "TOLET24_ENV": f_t24_env,
                "TOLET24_SEARCH_URL": f_t24_search.strip(),
                "TOLET24_KNOWLEDGE_URL": f_t24_know.strip(),
                "TOLET24_API_KEY": f_t24_key.strip(),
                "TOLET24_WEBHOOK_SECRET": f_t24_whsec.strip(),
                "IG_BUSINESS_ACCOUNT_ID": f_ig_id,
                "TIKTOK_ACCESS_TOKEN": f_tt_token,
                "PUBLIC_BASE_URL": f_pub_url.rstrip("/"),
                "WHATSAPP_PHONE_NUMBER_ID": f_wa_phone_id,
                "WHATSAPP_ACCESS_TOKEN": f_wa_token,
                "WHATSAPP_BROADCAST_TO": f_wa_broadcast.strip(),
                "WHATSAPP_VERIFY_TOKEN": f_wa_verify,
                "META_WEBHOOK_VERIFY_TOKEN": f_meta_verify.strip() or settings.meta_webhook_verify_token,
                "META_APP_SECRET": f_meta_secret,
                "TELEGRAM_BOT_TOKEN": f_tg_token,
                "TELEGRAM_CHAT_ID": f_tg_chat,
                "REPLY_DELAY_MIN_SEC": str(int(f_delay_min)),
                "REPLY_DELAY_MAX_SEC": str(int(f_delay_max)),
            }

            if bgm_upload is not None:
                bgm_dest = ASSETS_DIR / f"bgm{Path(bgm_upload.name).suffix or '.mp3'}"
                bgm_dest.write_bytes(bgm_upload.getvalue())
                updates["BGM_PATH"] = str(bgm_dest)

            if wm_upload is not None:
                wm_dest = ASSETS_DIR / f"watermark{Path(wm_upload.name).suffix or '.png'}"
                wm_dest.write_bytes(wm_upload.getvalue())
                updates["WATERMARK_PATH"] = str(wm_dest)

            if yt_secret_up is not None:
                cred_dir = PROJECT_ROOT / "credentials"
                cred_dir.mkdir(parents=True, exist_ok=True)
                sec_dest = cred_dir / "youtube_client_secrets.json"
                from modules.youtube_probe import save_secret
                save_secret(sec_dest,yt_secret_up.getvalue())
                updates["YOUTUBE_CLIENT_SECRETS_FILE"] = str(sec_dest)

            if yt_token_up is not None:
                tok_dest = PROJECT_ROOT / "credentials" / "youtube_token.json"
                tok_dest.parent.mkdir(parents=True, exist_ok=True)
                from modules.youtube_probe import save_secret
                save_secret(tok_dest,yt_token_up.getvalue())
                updates["YOUTUBE_TOKEN_FILE"] = str(tok_dest)

            save_env_settings(updates)
            st.success("✅ সব সেটিংস সেভ হয়েছে এবং রিয়েল-টাইম অ্যাক্টিভ হয়ে গেছে!")
            st.rerun()


# ------------------------------------------------------------------------------
# TAB: Central Autonomous Task, Failover & Self-Healing Hub
# ------------------------------------------------------------------------------
if active_page == "task_center":
    from ui.task_dashboard import render_task_center
    render_task_center(settings)


# ------------------------------------------------------------------------------
# TAB: Autonomous AI YouTube Studio (24-Stage Production & 16-Folder Workspace)
# ------------------------------------------------------------------------------
if active_page == "yt_studio":
    from modules.youtube_studio_engine import AutonomousYouTubeStudio, PUBLISHING_MODES

    studio_eng = AutonomousYouTubeStudio(settings=settings)
    st.subheader(":material/movie_edit: Autonomous AI YouTube Studio")
    st.caption("চ্যানেলের নিশ অনুযায়ী সাম্প্রতিক বিষয় যাচাই, স্ক্রিপ্ট, ভয়েস, সাবটাইটেল ও ভিডিও তৈরি। প্রকাশের আগে মান ও অনুমোদিত ফুটেজ পরীক্ষা করা হয়।")

    from ui.studio_schedule import schedule
    schedule(settings)
    ys_c1, ys_c2 = st.columns([1.1, 1.3])
    with ys_c1:
        st.markdown("#### 📺 Channel Profile & Production Launch")
        with st.form("yt_studio_launch_form"):
            ys_ch = st.text_input("Channel Name", value="Main Channel")
            ys_niche = st.text_input("Channel Niche", value=settings.channel_niche)
            ys_lang = st.selectbox("Content Language", ["Bangla", "English"], index=0 if "bangla" in settings.content_language.lower() else 1)
            ys_mode = st.selectbox(
                "Publishing Mode",
                [m for m in PUBLISHING_MODES if m != "fully_autonomous"],
                index=1,
                format_func=lambda m: {"draft": "Draft Mode", "approval_required": "Approval Required Mode", "fully_autonomous": "Fully Autonomous Mode"}.get(m, m),
            )
            ys_topic = st.text_input("Video Topic (খালি রাখলে Google Trends / Reddit / YouTube থেকে অটো-সিলেক্ট হবে)", placeholder="e.g., How AI Agents Automate Real Estate in Bangladesh")
            ys_playlist = st.text_input("YouTube Playlist ID (Optional)", placeholder="PLxxxxxxxxxxxx")
            ys_publish_at = st.text_input("Schedule publishAt ISO-8601 (Optional)", placeholder="2027-01-05T14:00:00Z")
            ys_render = st.checkbox("🎬 Render Real Media (Multi-Scene xfade + BGM Ducking + 1080p MP4 -14 LUFS + 3 PNG Thumbnails + 3 Captioned Shorts)", value=True)
            st.caption("Draft and approval modes keep files local. Use Channel settings above for authorized automatic uploads.")
            st.caption(f"Channel ID: {settings.youtube_channel_id or 'unset'} · {'Dry run' if settings.dry_run else 'Live'}")
            if st.form_submit_button("🚀 Run Autonomous YouTube Studio Pipeline", type="primary", width="stretch"):
                from modules.operations import Ops
                try:
                    jid = Ops(settings).enqueue_studio(ys_topic, channel_name=ys_ch, niche=ys_niche,
                        language=ys_lang, publishing_mode=ys_mode, render_media=ys_render,
                        playlist_id=ys_playlist.strip(), publish_at=ys_publish_at.strip())
                    st.success(f"Queued #{jid}. Track stages and retries under System health & jobs.")
                except ValueError as exc:
                    st.error(str(exc))

    with ys_c2:
        st.markdown("#### 📊 Recent Studio Projects, Media & QA Reports")
        query = st.text_input("Search by channel, topic or project ID").strip().casefold()
        page = st.number_input("ভিডিও আর্কাইভ · পৃষ্ঠা",min_value=1,value=1,key="studio_archive_"+query)
        with studio_eng.connect() as conn:
            projs = [dict(r) for r in conn.execute("""
                SELECT * FROM yt_studio_projects WHERE instr(lower(channel_name||' '||topic||' '||project_id),?)>0
                ORDER BY updated_at DESC,project_id DESC LIMIT 20 OFFSET ?""",(query,(page-1)*20))]
        if not projs:
            st.info("এই পৃষ্ঠায় কোনো ভিডিও পাওয়া যায়নি।")
        else:
            for p in projs:
                with st.expander(
                    f"{p['project_id']} · {p['status']} · Files {p['qa_score']}/100 · {p['topic'][:55]}",
                    expanded=False,
                ):
                    st.markdown(f"**Channel:** {p['channel_name']} | **Mode:** `{p['publishing_mode']}` | **Opportunity Score:** `{p['opportunity_score']}/100`")
                    if p.get("published_url"):
                        st.markdown(f"📺 **YouTube URL:** {p['published_url']}")
                    if p.get("status") in ("BLOCKED", "FAILED"):
                        st.info("Check System health & jobs for pending retries. Verify any unconfirmed upload in YouTube Studio before publishing again.")
                    st.code(p.get("project_dir", ""), language="text")
                    try:
                        rep_data = json.loads(p.get("report_json") or "{}")
                        if rep_data:
                            tfiles = [tf for tf in (rep_data.get("thumbnail_files") or []) if tf and Path(tf).is_file()]
                            if tfiles:
                                tcols = st.columns(len(tfiles))
                                for tc, tf in zip(tcols, tfiles):
                                    tc.image(tf, caption=Path(tf).name, width="stretch")
                            fvid = rep_data.get("final_video_file") or ""
                            if fvid and Path(fvid).is_file() and st.checkbox("মূল ভিডিও চালান",key=f"main_{fvid}"):
                                captions = Path(fvid).parent.parent/"08-Subtitles"/"subtitles.vtt"
                                st.video(fvid,subtitles=str(captions) if captions.is_file() else None)
                            for clip in rep_data.get("short_files",[]):
                                if Path(clip).is_file() and st.checkbox(Path(clip).name,key=f"play_{clip}"):
                                    st.video(clip)
                            for technical in (Path(p["project_dir"])/"15-Quality-Reports").glob("*.technical.json"):
                                st.caption(technical.name)
                                st.json(json.loads(technical.read_text(encoding="utf8")))
                            st.json(rep_data)
                    except Exception:
                        pass


# ------------------------------------------------------------------------------
# TAB: Dedicated Facebook Page Autopilot, Followers, Comments & Messenger Logs
# ------------------------------------------------------------------------------
if active_page == "fb_page":
    from database.community_db import CommunityDB
    from modules.fb_auto_poller import FacebookAutoPoller
    from modules.voice_tools import VoiceToolRegistry

    st.subheader(":material/thumb_up: Facebook Page 24/7 Autopilot & Live Monitor")
    comm_db = CommunityDB(settings.db_path)
    fb_stats = comm_db.get_facebook_stats()
    vt = VoiceToolRegistry(settings, db)
    page_info = vt.get_connected_facebook_page()

    live_sending = bool(not settings.dry_run and settings.fb_page_id and settings.fb_page_access_token)
    if page_info.get("connected"):
        st.success(
            f"✅ কানেক্টেড পেজ: **{page_info.get('page_name', 'ToLet24')}** (ID: `{page_info.get('page_id')}`) · "
            f"অটো-রিপ্লাই স্ট্যাটাস: **{'🟢 ২৪/৭ লাইভ চালু (প্রতি ১৫ সেকেন্ডে অটো-চেক)' if live_sending else '🟡 Dry Run / টোকেন প্রয়োজন'}**"
        )
    else:
        st.warning(f"ফেসবুক পেজ কানেক্ট করা নেই বা টোকেন চেক করুন: {page_info.get('error', '')}")

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("মোট ফলোয়ার (Followers)", f"{int(page_info.get('followers') or 0):,}")
    m2.metric("মেসেঞ্জার অটো-রিপ্লাই", f"{fb_stats['total_dms_replied']:,}")
    m3.metric("কমেন্ট অটো-রিপ্লাই", f"{fb_stats['total_comments_replied']:,}")
    m4.metric("আজকের মোট রিপ্লাই", f"{fb_stats['today_replied']:,}")

    act_c1, act_c2 = st.columns([1.2, 2.8])
    with act_c1:
        if st.button("⚡ এখনই পেন্ডিং মেসেজ ও কমেন্ট চেক করুন", type="primary", width="stretch", key="fb_page_poll_now"):
            with st.spinner("ফেসবুক পেজের নতুন মেসেজ ও কমেন্ট চেক করা হচ্ছে..."):
                poll_res = FacebookAutoPoller(settings).poll_once()
            st.success(
                f"সম্পন্ন: {poll_res.get('dms_replied', 0)}টি মেসেঞ্জার রিপ্লাই, "
                f"{poll_res.get('comments_replied', 0)}টি কমেন্ট রিপ্লাই "
                f"(স্কিপড/আগেই রিপ্লাইড: {poll_res.get('skipped', 0)})"
            )
            st.rerun()
    with act_c2:
        st.caption(
            "🛡️ ডুপ্লিকেট প্রোটেকশন সক্রিয়: প্রতিটি কমেন্ট ও মেসেজে ঠিক ১ বারই রিপ্লাই দেওয়া হয়; "
            "একই ইউজারের একাধিক পরপর মেসেজ একসাথে পড়ে ToLet24.com থেকে লোকেশন ও বাজেট অনুযায়ী পূর্ণ বাসার বিবরণ ও লিংক পাঠানো হয়।"
        )

    st.divider()
    st.markdown("#### 💬 সেভ করা সব মেসেঞ্জার মেসেজ ও কমেন্ট রিপ্লাই হিস্ট্রি")
    f_c1, f_c2 = st.columns([1, 2])
    with f_c1:
        fb_filter = st.selectbox(
            "ফিল্টার করুন",
            options=["all", "dm", "comment"],
            format_func=lambda x: "সব (মেসেজ + কমেন্ট)" if x == "all" else ("📩 শুধু মেসেঞ্জার মেসেজ" if x == "dm" else "💬 শুধু পেজ কমেন্ট"),
            key="fb_page_log_filter",
        )
    with f_c2:
        fb_search = st.text_input("খুঁজুন (ইউজার মেসেজ বা রিপ্লাই)", placeholder="যেমন: মিরপুর, উত্তরা, ফ্ল্যাট...", key="fb_page_log_search")

    logs = comm_db.get_recent_logs(
        limit=200,
        platform="facebook",
        interaction_type="" if fb_filter == "all" else fb_filter,
    )
    if fb_search.strip():
        q_low = fb_search.strip().lower()
        logs = [
            row for row in logs
            if q_low in str(row.get("user_text") or "").lower() or q_low in str(row.get("bot_reply") or "").lower()
        ]

    if not logs:
        st.info("এখনো কোনো ফেসবুক মেসেজ বা কমেন্ট রিপ্লাই সেভ হয়নি। নতুন মেসেজ বা কমেন্ট এলেই এখানে অটোমেটিক সেভ হবে।")
    else:
        for row in logs[:60]:
            badge = "📩 Messenger DM" if row.get("interaction_type") == "dm" else "💬 Page Comment"
            with st.expander(f"{badge} · {row.get('replied_at', '')} · {str(row.get('user_text') or '')[:75]}", expanded=False):
                st.markdown(f"**👤 ইউজার:** {row.get('user_text', '')}")
                st.markdown(f"**🤖 Edge Assistant রিপ্লাই:**\n\n{row.get('bot_reply', '')}")
                st.caption(f"ID: `{row.get('external_id', '')}`")

    st.divider()
    with st.expander("📰 সাম্প্রতিক ফেসবুক পেজ পোস্টসমূহ (Live)", expanded=False):
        posts_res = vt.read_facebook_page_posts(limit=5)
        if posts_res.get("ok") and posts_res.get("posts"):
            for p in posts_res["posts"]:
                st.markdown(f"- **{p.get('created_time', '')[:16]}** — {str(p.get('message') or '(ছবি/ভিডিও পোস্ট)')[:160]}")
        else:
            st.caption(posts_res.get("error") or "কোনো সাম্প্রতিক পোস্ট পাওয়া যায়নি।")


# ------------------------------------------------------------------------------
# TAB: Competitor & Viral Trend Spy (YouTube + Facebook) + A/B Tester
# ------------------------------------------------------------------------------
if active_page == "spy":
    from modules.trend_spy import TrendSpyEngine

    spy_engine = TrendSpyEngine(settings=settings)
    st.subheader(":material/trending_up: কম্পিটিটর ও ভাইরাল ট্রেন্ড স্পাই (YouTube + Facebook) + অটো হুক অপটিমাইজার")
    st.caption(
        "কম্পিটিটর YouTube চ্যানেল (@handle বা URL) অথবা Facebook নিশ অ্যাড করুন — ব্যাকগ্রাউন্ড ওয়ার্কার প্রতি ৬ ঘণ্টায় স্বয়ংক্রিয়ভাবে ভাইরাল ট্রেন্ড স্ক্যান করে "
        "আপনার জন্য শক্তিশালী বাংলা কাউন্টার-টপিক ও ৩ সেকেন্ডের হুক তৈরি করে।"
    )

    with st.expander("🎯 রিয়েল-টাইম কমেন্ট ও ভিউয়ার সাজেশন → অটো স্ক্রিপ্ট হুক অপটিমাইজার", expanded=False):
        from modules.audience_hook_optimizer import AudienceHookOptimizer
        opt_c1, opt_c2 = st.columns(2)
        with opt_c1:
            opt_topic = st.text_input("ভিডিওর বিষয় / টপিক", placeholder="যেমন: মিরপুরে কম দামে ফ্যামিলি ফ্ল্যাট বা ফটোগ্রাফি টিপস", key="opt_hook_topic")
            opt_cur_hook = st.text_input("বর্তমান স্ক্রিপ্ট হুক (ঐচ্ছিক)", placeholder="আপনার বর্তমান প্রথম লাইন", key="opt_hook_cur")
        with opt_c2:
            opt_extra = st.text_area("অতিরিক্ত ভিউয়ার কমেন্ট / সাজেশন (ঐচ্ছিক, প্রতি লাইনে একটি)", height=108, key="opt_hook_extra")
        opt_save_rule = st.checkbox("অপটিমাইজড রুলটি ভবিষ্যতের সব স্ক্রিপ্টের জন্য স্বয়ংক্রিয়ভাবে সেভ করুন (ai_learnings)", value=True, key="opt_hook_save")
        if st.button("⚡ লাইভ কমেন্ট বিশ্লেষণ করে হুক অপটিমাইজ করুন", type="primary", key="opt_hook_run"):
            if opt_topic.strip():
                with st.spinner("লাইভ কমেন্ট ও ভিউয়ার সাজেশন বিশ্লেষণ করা হচ্ছে..."):
                    extra_list = [ln.strip() for ln in opt_extra.splitlines() if ln.strip()]
                    opt_res = AudienceHookOptimizer(settings).optimize_script_hook(
                        topic=opt_topic.strip(),
                        current_hook=opt_cur_hook.strip(),
                        custom_comments=extra_list,
                        save_learning_rule=opt_save_rule,
                    )
                st.success(f"✅ {opt_res['comments_analyzed']}টি রিয়েল-টাইম কমেন্ট বিশ্লেষণ সম্পন্ন ({opt_res['provider']})")
                st.markdown(f"**🔥 আপগ্রেডেড টপিক:** {opt_res['upgraded_topic']}")
                st.markdown(f"**🎣 সেরা ৩-সেকেন্ড হুক:** {opt_res['rewritten_hook']}")
                if opt_res.get("recommended_hooks"):
                    st.markdown("**বিকল্প হুকসমূহ:**")
                    for hk in opt_res["recommended_hooks"]:
                        st.markdown(f"- {hk}")
                if opt_res.get("cta_line"):
                    st.info(f"💬 CTA: {opt_res['cta_line']}")
                if opt_res.get("saved_learning_id"):
                    st.caption(f"🧠 অটো-লার্নিং রুল #{opt_res['saved_learning_id']} সেভ হয়েছে — পরের ভিডিও স্ক্রিপ্টে স্বয়ংক্রিয়ভাবে যুক্ত হবে।")
            else:
                st.warning("আগে একটি ভিডিওর বিষয় / টপিক লিখুন।")

    spy_col1, spy_col2 = st.columns([1.15, 1.35])

    with spy_col1:
        st.markdown("#### ➕ কম্পিটিটর চ্যানেল / নিশ যোগ করুন")
        with st.form("add_competitor_form", clear_on_submit=True):
            c_plat = st.selectbox("প্ল্যাটফর্ম", ["youtube", "facebook"], format_func=lambda x: "▶️ YouTube Channel" if x == "youtube" else "📘 Facebook Page / Niche")
            c_ref = st.text_input("Channel @handle / URL / UC ID অথবা FB Niche", placeholder="যেমন: @MrBeast বা @DhakaPhotography বা Photo Studio BD")
            c_name = st.text_input("নাম (ঐচ্ছিক)", placeholder="যেমন: Top BD Creator")
            if st.form_submit_button("ট্র্যাকার লিস্টে যোগ করুন", icon=":material/add_circle:", type="primary", width="stretch"):
                if c_ref.strip():
                    with st.spinner("চ্যানেল ভেরিফাই ও সেভ করা হচ্ছে..."):
                        saved_comp = spy_engine.add_competitor(platform=c_plat, channel_ref=c_ref.strip(), name=c_name.strip())
                    st.success(f"✅ যোগ হয়েছে: {saved_comp.get('name')} ({saved_comp.get('resolved_id') or saved_comp.get('platform')})")
                    st.rerun()
                else:
                    st.error("চ্যানেল হ্যান্ডেল, URL বা নিশ দিন।")

        tracked = spy_engine.list_competitors()
        if tracked:
            st.markdown(f"**ট্র্যাক করা কম্পিটিটর ({len(tracked)}টি):**")
            for comp in tracked:
                r1, r2 = st.columns([4, 1])
                icon = "▶️" if comp["platform"] == "youtube" else "📘"
                r1.markdown(
                    f"{icon} **{comp['name']}** (`{comp['channel_ref']}`) "
                    f"— *Last scan: {comp['last_scanned_at'] or 'Not scanned'}*"
                )
                if r2.button("✕", key=f"del_comp_{comp['id']}", help="মুছুন"):
                    spy_engine.delete_competitor(comp["id"])
                    st.rerun()

            if st.button("সব কম্পিটিটর এখনই লাইভ স্ক্যান করুন (Find Outliers)", icon=":material/radar:", type="primary", width="stretch"):
                with st.spinner("YouTube RSS + Facebook ট্রেন্ড স্ক্যান ও AI আউটলায়ার বিশ্লেষণ চলছে..."):
                    scan_res = spy_engine.scan_all_competitors(max_outliers_per_channel=3)
                st.success(
                    f"✅ {scan_res.get('scanned_channels', 0)}টি চ্যানেল স্ক্যান করে "
                    f"**{scan_res.get('outliers_found', 0)}টি ভাইরাল আউটলায়ার** পাওয়া গেছে!"
                )
                st.rerun()
        else:
            st.info("কোনো কম্পিটিটর যোগ করা নেই। উপরে আপনার নিশের ১-৩টি YouTube @handle বা Facebook নিশ যোগ করুন।")

    with spy_col2:
        st.markdown("#### 🔥 ভাইরাল টাইটেল ও থাম্বনেইল A/B টেস্টার (AI CTR Predictor)")
        with st.form("ab_test_form"):
            ab_plat = st.selectbox("টার্গেট প্ল্যাটফর্ম", ["youtube", "facebook"], format_func=lambda x: "▶️ YouTube" if x == "youtube" else "📱 Facebook Reels")
            ab_topic = st.text_input("মূল ভিডিও টপিক", placeholder="যেমন: ফটো স্টুডিওতে AI দিয়ে প্রফেশনাল ওয়েডিং এডিটিং")
            va1, va2 = st.columns(2)
            with va1:
                ab_title_a = st.text_input("Variant A — টাইটেল / হুক", placeholder="AI দিয়ে ছবি এডিট করার সহজ নিয়ম")
                ab_thumb_a = st.text_input("Variant A — থাম্বনেইল আইডিয়া", placeholder="ল্যাপটপ স্ক্রিন + 'AI Edit'")
            with va2:
                ab_title_b = st.text_input("Variant B — টাইটেল / হুক", placeholder="এই ১টি AI টুলে ফটো স্টুডিওর আয় ৩ গুণ!")
                ab_thumb_b = st.text_input("Variant B — থাম্বনেইল আইডিয়া", placeholder="Before/After ছবি + '৩ গুণ আয়!'")

            run_ab = st.form_submit_button("AI CTR A/B টেস্ট চালান", icon=":material/science:", type="primary", width="stretch")

        if run_ab:
            if not (ab_topic.strip() and ab_title_a.strip() and ab_title_b.strip()):
                st.error("টপিক এবং Variant A ও B-এর টাইটেল দিন।")
            else:
                with st.spinner("Gemini বাংলাদেশি অডিয়েন্সের CTR প্রেডিকশন বিশ্লেষণ করছে..."):
                    ab_res = spy_engine.ab_test_variants(
                        topic=ab_topic.strip(),
                        title_a=ab_title_a.strip(),
                        thumb_a=ab_thumb_a.strip(),
                        title_b=ab_title_b.strip(),
                        thumb_b=ab_thumb_b.strip(),
                        platform=ab_plat,
                    )
                st.session_state["last_ab_result"] = ab_res

        if st.session_state.get("last_ab_result"):
            res = st.session_state["last_ab_result"]
            st.success(f"🏆 বিজয়ী: **Variant {res.get('winner', 'A')}**")
            m1, m2 = st.columns(2)
            m1.metric("Variant A Score", f"{res.get('score_a', 0)}/100", f"CTR ~{res.get('predicted_ctr_a', 'N/A')}")
            m2.metric("Variant B Score", f"{res.get('score_b', 0)}/100", f"CTR ~{res.get('predicted_ctr_b', 'N/A')}")
            st.write(f"**বিশ্লেষণ:** {res.get('bangla_verdict', '')}")
            st.info(
                f"🚀 **সুপার-টাইটেল:** {res.get('improved_super_title', '')}\n\n"
                f"🖼️ **থাম্বনেইল টেক্সট:** {res.get('improved_thumbnail_text', '')}"
            )

    st.divider()
    st.markdown("#### 📈 শনাক্তকৃত ভাইরাল আউটলায়ার ভিডিও ও বাংলা কাউন্টার-আইডিয়া")
    outliers = spy_engine.list_outliers(limit=20)
    if outliers:
        for out in outliers:
            with st.container(border=True):
                o1, o2 = st.columns([4, 1])
                icon = "▶️" if out["platform"] == "youtube" else "📘"
                views_txt = f"{out['views']:,} views" if out["views"] else "Trending Now"
                o1.markdown(
                    f"{icon} **[{out['video_title']}]({out['video_url']})** — *{out['channel_name']}* "
                    f"| 🔥 **{out['outlier_score']}x Outlier** | 👁️ {views_txt}"
                )
                if out.get("why_viral"):
                    o1.caption(f"💡 কেন ভাইরাল: {out['why_viral']}")
                if out.get("bangla_counter_topic"):
                    o1.markdown(f"🎯 **আপনার কাউন্টার-টপিক:** `{out['bangla_counter_topic']}`")
                if out.get("bangla_hook"):
                    o1.markdown(f"🪝 **৩-সেকেন্ড বাংলা হুক:** *{out['bangla_hook']}*")
                if o2.button("🎬 Short বানাও", key=f"gen_out_{out['id']}", width="stretch"):
                    counter_topic = out.get("bangla_counter_topic") or out["video_title"]
                    from modules.voice_tools import VoiceToolRegistry

                    vt = VoiceToolRegistry(settings=settings, db=db)
                    job = vt.trigger_video_generation(topic=counter_topic, video_format="short")
                    st.success(f"🚀 ব্যাকগ্রাউন্ডে Short ভিডিও তৈরি শুরু হয়েছে! (PID: {job.get('pid', 'queued')})")
    else:
        st.info("এখনো কোনো আউটলায়ার স্ক্যান করা হয়নি। উপরে কম্পিটিটর যোগ করে 'লাইভ স্ক্যান' বাটনে ক্লিক করুন।")


# ------------------------------------------------------------------------------
# TAB: Multi-Platform Auto-Publisher (Instagram Reels + TikTok) & WhatsApp Leads
# ------------------------------------------------------------------------------
if active_page == "multi":
    from modules.multi_publisher import MultiPlatformEngine

    mp_engine = MultiPlatformEngine(settings=settings)
    st.subheader(":material/public: মাল্টি-প্ল্যাটফর্ম অটো পাবলিশার (Instagram Reels + TikTok + WhatsApp Business)")

    m_col1, m_col2 = st.columns([1.1, 1.2])

    with m_col1:
        st.markdown("#### 📸 Instagram Reels ও 🎵 TikTok ১-ক্লিক পাবলিশার")
        out_mp4s = list_output_videos(settings.output_dir)
        mp4_options = [str(p) for p in out_mp4s]

        chosen_video = st.selectbox(
            "তৈরি হওয়া ভিডিও সিলেক্ট করুন (`output/`)",
            options=mp4_options if mp4_options else ["(কোনো MP4 ফাইল নেই)"],
            key="mp_video_select",
        )
        uploaded_mp4 = st.file_uploader("অথবা নতুন ৯:১৬ MP4 আপলোড করুন", type=["mp4", "mov"], key="mp_upload_mp4")
        if uploaded_mp4 is not None:
            saved_up = Path(settings.output_dir) / Path(uploaded_mp4.name).name
            saved_up.parent.mkdir(parents=True, exist_ok=True)
            saved_up.write_bytes(uploaded_mp4.getvalue())
            chosen_video = str(saved_up)
            st.success(f"✅ আপলোড হয়েছে: {saved_up.name}")

        mp_caption = st.text_area(
            "ক্যাপশন ও হ্যাশট্যাগ (বাংলা / English)",
            placeholder="আপনার ভিডিওর আকর্ষণীয় ক্যাপশন ও #Reels #Bangladesh হ্যাশট্যাগ লিখুন...",
            height=110,
            key="mp_caption",
        )
        ig_pub_url = st.text_input(
            "পাবলিক MP4 URL (ঐচ্ছিক — খালি রাখলে PUBLIC_BASE_URL/media/output/... ব্যবহার হবে)",
            placeholder="https://yourdomain.com/media/output/video.mp4",
            key="mp_ig_url",
        )

        pb1, pb2 = st.columns(2)
        with pb1:
            if st.button("Instagram Reels পাবলিশ", icon=":material/photo_camera:", type="primary", width="stretch"):
                if not mp4_options and uploaded_mp4 is None:
                    st.error("আগে একটি MP4 ভিডিও সিলেক্ট বা আপলোড করুন।")
                else:
                    with st.spinner("Instagram Graph API-তে Reel আপলোড হচ্ছে..."):
                        ig_res = mp_engine.publish_instagram_reel(
                            video_path=chosen_video,
                            caption=mp_caption,
                            public_video_url=ig_pub_url,
                        )
                    if ig_res.get("status") == "published":
                        st.success(f"✅ Instagram Reel পাবলিশ হয়েছে! Media ID: `{ig_res.get('media_id')}`")
                    else:
                        st.warning(ig_res.get("message", "Instagram publish failed."))
        with pb2:
            if st.button("TikTok-এ পাবলিশ", icon=":material/music_note:", type="primary", width="stretch"):
                if not mp4_options and uploaded_mp4 is None:
                    st.error("আগে একটি MP4 ভিডিও সিলেক্ট বা আপলোড করুন।")
                else:
                    with st.spinner("TikTok Content Posting API v2-এ আপলোড হচ্ছে..."):
                        tt_res = mp_engine.publish_tiktok_video(
                            video_path=chosen_video,
                            caption=mp_caption,
                        )
                    if tt_res.get("status") == "published":
                        st.success(f"✅ TikTok-এ পাবলিশ হয়েছে! Publish ID: `{tt_res.get('publish_id')}`")
                    else:
                        st.warning(tt_res.get("message", "TikTok publish failed."))

        recent_posts = mp_engine.list_posts(limit=10)
        if recent_posts:
            st.markdown("**সাম্প্রতিক মাল্টি-প্ল্যাটফর্ম পাবলিশ লগ:**")
            for p in recent_posts:
                st.caption(f"• [{p['platform']}] `{p['video_file']}` → ID: `{p['external_id']}` ({p['created_at']})")

    with m_col2:
        st.markdown("#### 💬 WhatsApp Business AI অটো-রিপ্লাই ও লিড ক্যাপচার")
        webhook_hint = f"{settings.public_base_url or 'https://your-hostvra-domain.com'}/webhook/whatsapp"
        st.info(
            f"🔗 **Meta WhatsApp Webhook URL:** `{webhook_hint}`\n\n"
            f"🔑 **Verify Token:** `{settings.whatsapp_verify_token}` "
            "(Settings & Keys ট্যাব থেকে পরিবর্তন করা যাবে)"
        )

        with st.form("wa_send_form", clear_on_submit=True):
            wa_to = st.text_input("ক্লায়েন্টের WhatsApp নম্বর (কান্ট্রি কোডসহ)", placeholder="88017XXXXXXXX")
            wa_msg = st.text_area("মেসেজ লিখুন", placeholder="আসসালামু আলাইকুম, আমাদের স্টুডিও প্যাকেজ সম্পর্কে...", height=80)
            if st.form_submit_button("WhatsApp মেসেজ পাঠান", icon=":material/send:", type="primary", width="stretch"):
                if wa_to.strip() and wa_msg.strip():
                    w_res = mp_engine.send_whatsapp_message(wa_to.strip(), wa_msg.strip())
                    if w_res.get("status") == "sent":
                        st.success("✅ WhatsApp মেসেজ সফলভাবে পাঠানো হয়েছে!")
                    else:
                        st.warning(w_res.get("message", "WhatsApp send failed."))
                else:
                    st.error("নম্বর এবং মেসেজ দিন।")

        leads = mp_engine.list_whatsapp_leads(limit=30)
        st.markdown(f"**ক্যাপচার করা ক্লায়েন্ট লিড ({len(leads)}টি):**")
        if leads:
            for ld in leads:
                with st.container(border=True):
                    l1, l2 = st.columns([3.5, 1.5])
                    l1.markdown(
                        f"👤 **{ld['sender_name'] or ld['phone']}** (`{ld['phone']}`) — "
                        f"🎯 `{ld['interested_service'] or 'General'}` | স্ট্যাটাস: **{ld['status']}**"
                    )
                    l1.caption(f"মেসেজ: {ld['last_message']} | AI সারাংশ: {ld['lead_summary']}")
                    new_st = l2.selectbox(
                        "স্ট্যাটাস",
                        ["new", "contacted", "booked"],
                        index=["new", "contacted", "booked"].index(ld["status"]) if ld["status"] in ("new", "contacted", "booked") else 0,
                        key=f"wa_st_{ld['id']}",
                        label_visibility="collapsed",
                    )
                    if new_st != ld["status"]:
                        mp_engine.update_lead_status(ld["id"], new_st)
                        st.rerun()
        else:
            st.caption("WhatsApp Webhook কানেক্ট করলে ক্লায়েন্টদের বুকিং ও প্যাকেজ ইনকোয়ারি এখানে অটোমেটিক লিড হিসেবে জমা হবে।")


# ------------------------------------------------------------------------------
# TAB: Weekly Income, Expense & Executive Analytics PDF / Telegram Report
# ------------------------------------------------------------------------------
if active_page == "reports":
    from ui.task_reports import render_reports
    render_reports(settings)

if active_page == "finance":
    from modules.weekly_report import WeeklyReportEngine

    rep_engine = WeeklyReportEngine(settings=settings)
    st.subheader(":material/account_balance_wallet: সাপ্তাহিক ইনকাম, খরচ ও এক্সিকিউটিভ গ্রোথ রিপোর্ট (PDF + Bangla Voice + Telegram)")

    period_days = st.selectbox("রিপোর্ট সময়কাল", [7, 14, 30], index=0, format_func=lambda d: f"গত {d} দিন")
    fin_m = rep_engine.get_period_metrics(days=period_days)

    fk1, fk2, fk3, fk4 = st.columns(4)
    fk1.metric("মোট আয় (BDT)", f"৳{fin_m['total_income']:,.0f}")
    fk2.metric("মোট খরচ (BDT)", f"৳{fin_m['total_expense']:,.0f}")
    fk3.metric("নিট মুনাফা (BDT)", f"৳{fin_m['net_profit']:,.0f}")
    fk4.metric("প্রফিট মার্জিন", f"{fin_m['profit_margin_pct']}%")

    f_col1, f_col2 = st.columns([1.05, 1.35])

    with f_col1:
        st.markdown("#### ➕ আয় / খরচ যোগ করুন")
        with st.form("ledger_add_form", clear_on_submit=True):
            le_type = st.radio("ধরন", ["income", "expense"], horizontal=True, format_func=lambda x: "💵 আয় (Income)" if x == "income" else "💸 খরচ (Expense)")
            le_cat = st.selectbox(
                "ক্যাটাগরি",
                ["photo_studio", "client_booking", "youtube", "facebook", "ads", "equipment", "other"],
            )
            le_amt = st.number_input("টাকার পরিমাণ (৳ BDT)", min_value=1.0, step=100.0, value=1000.0)
            le_note = st.text_input("বিবরণ", placeholder="যেমন: ওয়েডিং ফটোগ্রাফি অ্যাডভান্স / ফেসবুক বুস্ট")
            le_date = st.date_input("তারিখ")
            if st.form_submit_button("হিসাব সেভ করুন", icon=":material/save:", type="primary", width="stretch"):
                rep_engine.add_entry(
                    entry_type=le_type,
                    category=le_cat,
                    amount=float(le_amt),
                    note=le_note,
                    entry_date=le_date.strftime("%Y-%m-%d"),
                )
                st.success("✅ হিসাব সেভ হয়েছে!")
                st.rerun()

        entries = rep_engine.list_entries(limit=25)
        if entries:
            st.markdown("**সাম্প্রতিক আয়-ব্যয় তালিকা:**")
            for ent in entries:
                ec1, ec2 = st.columns([4, 1])
                badge = "🟢 +" if ent["entry_type"] == "income" else "🔴 -"
                ec1.markdown(
                    f"{badge}**৳{ent['amount']:,.0f}** `{ent['category']}` — {ent['note'] or 'No note'} *({ent['entry_date']})*"
                )
                if ec2.button("✕", key=f"del_le_{ent['id']}", help="মুছুন"):
                    rep_engine.delete_entry(ent["id"])
                    st.rerun()

    with f_col2:
        st.markdown("#### 📊 এক্সিকিউটিভ রিপোর্ট জেনারেটর (PDF + বাংলা ভয়েস নোট + টেলিগ্রাম)")
        st.caption(
            "প্রতি শুক্রবার রাত ৯টায় Cron অটোমেটিক এই রিপোর্ট আপনার টেলিগ্রামে পাঠাবে (`scripts/send_weekly_report.py`), "
            "অথবা নিচের বাটন দিয়ে এখনই তৈরি ও ডাউনলোড করুন।"
        )
        rb1, rb2 = st.columns(2)
        with rb1:
            gen_rep_btn = st.button("এখনই PDF + বাংলা ভয়েস রিপোর্ট তৈরি করুন", icon=":material/picture_as_pdf:", type="primary", width="stretch")
        with rb2:
            gen_tg_btn = st.button("তৈরি করে সরাসরি টেলিগ্রামে পাঠান", icon=":material/send:", width="stretch")

        if gen_rep_btn or gen_tg_btn:
            with st.spinner("এক্সিকিউটিভ PDF, AI বিশ্লেষণ ও বাংলাদেশি বাংলা ভয়েস নোট তৈরি হচ্ছে..."):
                rep_data = rep_engine.generate_weekly_report(days=period_days, send_telegram=gen_tg_btn)
            st.session_state["last_weekly_report"] = rep_data
            if gen_tg_btn:
                tg_res = rep_data.get("telegram_result") or {}
                if tg_res.get("status") == "sent":
                    st.success("✅ " + tg_res.get("message", "টেলিগ্রামে পাঠানো হয়েছে!"))
                else:
                    st.warning(tg_res.get("message", "টেলিগ্রাম সেট করা নেই।"))
            else:
                st.success("✅ এক্সিকিউটিভ PDF ও বাংলা ভয়েস নোট তৈরি হয়েছে!")

        if st.session_state.get("last_weekly_report"):
            rep = st.session_state["last_weekly_report"]
            ai_s = rep.get("ai_summary") or {}
            st.info(f"**{ai_s.get('headline', '')}**\n\n{ai_s.get('bangla_executive_summary', '')}")
            if ai_s.get("top_3_next_week_actions"):
                st.markdown("**🎯 আগামী সপ্তাহের ৩টি অগ্রাধিকার:**")
                for i, act in enumerate(ai_s["top_3_next_week_actions"], start=1):
                    st.markdown(f"{i}. {act}")

            vp = Path(rep.get("voice_path") or "")
            if vp.exists():
                st.markdown("**🎙️ বাংলা এক্সিকিউটিভ ভয়েস নোট:**")
                st.audio(vp.read_bytes(), format="audio/mpeg")

            pp = Path(rep.get("pdf_path") or "")
            if pp.exists():
                st.download_button(
                    "📥 Download Executive Analytics PDF",
                    data=pp.read_bytes(),
                    file_name=pp.name,
                    mime="application/pdf",
                    type="primary",
                    width="stretch",
                )
