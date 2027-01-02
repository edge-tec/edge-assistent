"""Streamlit Dashboard UI: Human-Like Voice & Subtitle Studio + HyperFrames & FFmpeg Rendering Studio."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

import streamlit as st

from config.settings import Settings
from modules.hybrid_video_engine import (
    RENDER_PROFILES,
    HybridVideoEngine,
    detect_ffmpeg_encoders,
    detect_hyperframes_cli,
)
from modules.subtitle_engine import WhisperSubtitleEngine
from modules.voice_engine import (
    DEFAULT_VOICES_BY_LOCALE,
    NARRATION_STYLE_PRESETS,
    VOICE_MODES,
    HumanVoiceEngine,
    PronunciationDictionary,
    VoiceStageBlockedError,
)


def render_voice_subtitle_render_studio(
    settings: Settings,
    save_env_fn: Callable[[dict[str, str]], None] | None = None,
) -> None:
    """Render the unified Voice Engine, Dual-Language Subtitle Studio & HyperFrames/FFmpeg Render Studio."""
    st.subheader(":material/record_voice_over: Human-Like Voice, Subtitle & Hybrid Render Studio")
    st.caption(
        "Multi-Provider Human-Like AI Voice Engine (bn-BD + English) • Whisper Dual-Language Subtitles "
        "• HyperFrames Compositions • FFmpeg Multi-Profile Mastering (-14 LUFS / -1 dBTP) & FFprobe QA"
    )

    voice_eng = HumanVoiceEngine(settings)
    sub_eng = WhisperSubtitleEngine(settings)
    hybrid_eng = HybridVideoEngine(settings)
    pdict = PronunciationDictionary()

    tabs = st.tabs(
        [
            "🎙️ Voice Engine & Preview",
            "🎭 Characters, Niche Lock & Schedules",
            "📖 Pronunciation Dictionary",
            "📝 Dual Subtitles & Whisper QA",
            "🎬 HyperFrames + FFmpeg Render Studio",
            "📘 Facebook Approval Queue",
            "🔑 Voice & Render Keys",
        ]
    )

    # ------------------------------------------------------------------
    # TAB 1: Voice Engine Audit, Provider Selection & Live Preview
    # ------------------------------------------------------------------
    with tabs[0]:
        audit = voice_eng.audit_existing_voice_system()
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Active Voice Mode", audit["voice_engine_mode"])
        c2.metric("Ready bn-BD Providers", len(audit["ready_bn_bd_providers"]))
        c3.metric("Ready English Providers", len(audit["ready_en_providers"]))
        c4.metric("Target QA Score", f"{audit['quality_target_score']}/100")

        with st.expander("🔍 Voice System Audit & Provider Readiness Table", expanded=False):
            st.success("Robotic OS voice fallback is permanently blocked. Only verified neural voice providers are permitted.")
            prov_rows = voice_eng.list_providers("bn-BD")
            st.dataframe(
                [
                    {
                        "Provider": p["name"],
                        "Tier": p["tier"],
                        "Status": "✅ Ready" if p["configured"] else f"⚠️ {p['status_reason']}",
                        "bn-BD Quality": p["quality_rating"],
                        "Emotion": "Yes" if p["supports_emotion"] else "Prosody",
                        "Commercial": "Yes" if p["commercial_ok"] else "Check License",
                        "Cost / 1K chars": f"${p['cost_per_1k_chars_usd']:.3f}",
                    }
                    for p in prov_rows
                ],
                width="stretch",
                hide_index=True,
            )

        st.markdown("#### 🎧 Script-to-Speech Optimizer, AI Voice Director & Live Voice Preview")
        vcol1, vcol2, vcol3 = st.columns(3)
        locale = vcol1.selectbox(
            "Language / Locale",
            ["bn-BD", "bn-IN", "en-US", "en-GB", "en-AU", "en-INTL"],
            key="vs_locale",
        )
        style = vcol2.selectbox(
            "Narration Style (AI Voice Director)",
            list(NARRATION_STYLE_PRESETS.keys()),
            key="vs_style",
        )
        mode = vcol3.selectbox(
            "Operating Mode",
            list(VOICE_MODES.keys()),
            index=list(VOICE_MODES.keys()).index(settings.voice_engine_mode)
            if settings.voice_engine_mode in VOICE_MODES
            else 4,
            key="vs_mode",
        )

        pcol1, pcol2 = st.columns(2)
        provs_for_loc = [p["id"] for p in voice_eng.list_providers(locale) if p["configured"]]
        provider_pick = pcol1.selectbox(
            "Preferred Provider (blank = Auto Smart Chain)",
            [""] + provs_for_loc,
            key="vs_provider",
        )
        default_v = DEFAULT_VOICES_BY_LOCALE.get(locale, {}).get(provider_pick or "edge_tts", "")
        voice_override = pcol2.text_input("Voice ID / Speaker Name", value=default_v, key="vs_voice_name")

        sample_default = (
            "২০২৭ সালে বাংলাদেশের AI ও প্রযুক্তি খাত ১৫০% গতিতে এগিয়ে যাচ্ছে—চলুন দেখি কীভাবে।"
            if locale.startswith("bn")
            else "In 2027, autonomous AI studios are transforming documentary storytelling at 10x speed."
        )
        sample_text = st.text_area("Narration Script (Original Written Text)", value=sample_default, height=110, key="vs_text")

        opt_preview = voice_eng.optimizer.optimize(sample_text, locale=locale)
        direction_preview = voice_eng.director.direct_scene(
            "preview", opt_preview["spoken"], section="hook", style=style, locale=locale
        )
        st.info(
            f"**Voice-Optimized Spoken Script:** {opt_preview['spoken']}\n\n"
            f"**AI Voice Director:** Emotion `{direction_preview.emotion}` · Speed `{direction_preview.speaking_speed}x` · "
            f"Pitch `{direction_preview.pitch_hz}` · Pause After `{direction_preview.pause_after_ms}ms`"
        )

        if st.button("🔊 Generate & Inspect Studio Voice Preview (-14 LUFS)", type="primary", key="vs_gen_btn"):
            with st.spinner("Synthesizing human-like voice, mastering to 48 kHz / -14 LUFS & running FFprobe QA..."):
                try:
                    preview_dir = Path(settings.output_dir) / "voice_previews"
                    res = voice_eng.synthesize_segment(
                        sample_text,
                        preview_dir / f"ui_preview_{int(time.time())}",
                        locale=locale,
                        style=style,
                        mode=mode,
                        preferred_provider=provider_pick,
                        voice_name=voice_override.strip(),
                        direction=direction_preview,
                        master=True,
                    )
                    st.session_state["vs_last_preview"] = res
                    st.success(
                        f"✅ Generated via `{res['provider']}` ({res['voice']}) · "
                        f"QA Score: **{res['qa']['score']}/100** · Duration: **{res['duration_sec']}s**"
                    )
                except VoiceStageBlockedError as exc:
                    st.error(f"⛔ Voice Stage Blocked: {exc.reason}")
                except Exception as exc:
                    st.error(f"Voice preview error: {exc}")

        last_prev = st.session_state.get("vs_last_preview")
        if last_prev and Path(last_prev.get("audio_path", "")).is_file():
            st.audio(Path(last_prev["audio_path"]).read_bytes(), format="audio/wav")
            with st.expander("📊 Real FFprobe / FFmpeg Voice Quality Report", expanded=True):
                st.json(last_prev["qa"])

    # ------------------------------------------------------------------
    # TAB 2: Voice Character Studio, Connected Channel Niche Lock & Daily Morning/Night Scheduler
    # ------------------------------------------------------------------
    with tabs[1]:
        from modules.video_production_core import (
            DURATION_PRESETS_SEC,
            VIDEO_PRODUCTION_TYPES,
            VOICE_CHARACTER_CATALOG,
            ChannelNicheLockManager,
            ChannelPublishingScheduler,
            plan_video_duration,
        )

        niche_mgr = ChannelNicheLockManager(settings)
        sched_mgr = ChannelPublishingScheduler(settings)

        st.markdown("#### 🎭 Voice Character Studio (Manual or Automatic)")
        cur_def = niche_mgr.get_default_voice_character("global") or {}
        vc1, vc2, vc3 = st.columns(3)
        vc_mode = vc1.radio("Selection Mode", ["manual", "auto"], index=0 if cur_def.get("mode") != "auto" else 1, horizontal=True, key="vc_mode_sel")
        vc_char = vc2.selectbox(
            "Voice Character",
            list(VOICE_CHARACTER_CATALOG.keys()),
            format_func=lambda k: VOICE_CHARACTER_CATALOG[k]["label"],
            key="vc_char_sel",
        )
        vc_loc = vc3.selectbox("Default Language", ["bn-BD", "bn-IN", "en-US", "en-GB", "en-AU"], key="vc_loc_sel")
        if st.button("💾 Save Default Voice Character", type="primary", key="vc_save_btn"):
            saved = niche_mgr.save_default_voice_character(
                scope_key="global",
                mode=vc_mode,
                character_id=vc_char,
                locale=vc_loc,
                style=VOICE_CHARACTER_CATALOG[vc_char]["style"],
                speed=VOICE_CHARACTER_CATALOG[vc_char]["speed"],
                stability=VOICE_CHARACTER_CATALOG[vc_char]["stability"],
            )
            st.success(f"✅ Default voice saved: `{saved['character_id']}` ({saved['mode']} · {saved['locale']})")

        st.divider()
        st.markdown("#### 🔒 Connected YouTube Channel Niche Lock")
        nl1, nl2, nl3 = st.columns(3)
        nl_cid = nl1.text_input("Channel ID", value=settings.youtube_channel_id or "main_channel", key="nl_cid")
        nl_name = nl2.text_input("Channel Name", value="Main YouTube Channel", key="nl_name")
        nl_niche = nl3.text_input("Locked Primary Niche", value=settings.channel_niche, key="nl_niche")
        nl4, nl5, nl6 = st.columns(3)
        nl_subs = nl4.text_input("Approved Sub-Niches (comma-separated)", value="AI Automation, Tech Documentary", key="nl_subs")
        nl_dur = nl5.selectbox("Default Duration", list(DURATION_PRESETS_SEC.keys()), index=5, key="nl_dur")
        nl_vtype = nl6.selectbox("Default Video Type", list(VIDEO_PRODUCTION_TYPES.keys()), key="nl_vtype")
        nl_auth = st.checkbox("Authorize changing existing locked niche (owner only)", value=False, key="nl_auth")
        if st.button("🔒 Save Channel Niche Lock", type="primary", key="nl_save_btn"):
            try:
                saved_ch = niche_mgr.save_channel_config(
                    channel_id=nl_cid.strip(),
                    channel_name=nl_name.strip(),
                    primary_niche=nl_niche.strip(),
                    approved_sub_niches=[x.strip() for x in nl_subs.split(",") if x.strip()],
                    default_duration_sec=DURATION_PRESETS_SEC[nl_dur],
                    default_video_type=nl_vtype,
                    default_language=vc_loc,
                    default_voice_character=vc_char,
                    owner_authorized_niche_change=nl_auth,
                )
                st.success(f"🔒 Locked channel `{saved_ch['channel_id']}` to niche **{saved_ch['primary_niche']}** ({nl_dur})")
            except Exception as exc:
                st.error(str(exc))

        st.divider()
        st.markdown("#### ⏰ Permanent Daily Channel Publishing Scheduler (Morning 06:00 / Night 22:00)")
        sc1, sc2, sc3, sc4 = st.columns(4)
        sc_label = sc1.text_input("Schedule Label", value="Morning Documentary", key="sc_label")
        sc_time = sc2.text_input("Publish Time (HH:MM 24h)", value="06:00", key="sc_time")
        sc_tz = sc3.text_input("Timezone", value="Asia/Dhaka", key="sc_tz")
        sc_dur = sc4.selectbox("Video Duration", list(DURATION_PRESETS_SEC.keys()), index=5, key="sc_dur")
        if st.button("➕ Add Permanent YouTube Auto-Publish Schedule", type="primary", key="sc_add_btn"):
            try:
                srec = sched_mgr.create_schedule(
                    channel_id=nl_cid.strip() or "main_channel",
                    label=sc_label.strip(),
                    publish_time_hhmm=sc_time.strip(),
                    timezone_name=sc_tz.strip(),
                    duration_sec=DURATION_PRESETS_SEC[sc_dur],
                    video_type=nl_vtype,
                    language=vc_loc,
                    voice_character=vc_char,
                    auto_publish_youtube=True,
                )
                st.success(f"✅ Scheduled `{srec['label']}` daily at `{srec['publish_time_hhmm']} {srec['timezone_name']}` (auto lead time: {srec['lead_time_minutes']} min; Facebook auto-upload permanently OFF)")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

        existing_scheds = sched_mgr.list_schedules()
        if existing_scheds:
            st.dataframe(
                [
                    {
                        "Label": s["label"],
                        "Channel": s["channel_id"],
                        "Publish Time": f"{s['publish_time_hhmm']} ({s['timezone_name']})",
                        "Duration": f"{s['duration_sec']}s",
                        "Lead Time": f"{s['lead_time_minutes']} min",
                        "Type": s["video_type"],
                        "YouTube Auto": "✅ Yes" if s["auto_publish_youtube"] else "No",
                        "Facebook Auto": "🔒 Manual Approval Only",
                    }
                    for s in existing_scheds
                ],
                width="stretch",
                hide_index=True,
            )

    # ------------------------------------------------------------------
    # TAB 3: Persistent Pronunciation Dictionary (bn-BD & English)
    # ------------------------------------------------------------------
    with tabs[2]:
        st.markdown("#### 📖 Persistent Bengali (bn-BD) & English Pronunciation Dictionary")
        st.caption(f"Stored permanently at `{pdict.path}` — applied automatically before every voiceover generation.")
        d_loc = st.radio("Dictionary Language", ["bn-BD", "en"], horizontal=True, key="pd_locale")
        dc1, dc2, dc3 = st.columns([2, 2, 1])
        new_term = dc1.text_input("Written Term / Acronym / Brand", placeholder="e.g. ToLet24 or NASA", key="pd_term")
        new_spoken = dc2.text_input("Natural Spoken Pronunciation", placeholder="e.g. টুলেট টোয়েন্টি ফোর", key="pd_spoken")
        with dc3:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button("➕ Save Entry", type="primary", width="stretch", key="pd_add"):
                if new_term.strip() and new_spoken.strip():
                    pdict.set_entry(new_term.strip(), new_spoken.strip(), locale=d_loc)
                    st.success(f"Saved `{new_term}` → `{new_spoken}`")
                    st.rerun()

        entries = pdict.get_all(d_loc)
        for term, spoken in sorted(entries.items()):
            r1, r2, r3 = st.columns([2, 3, 0.8])
            r1.code(term)
            r2.write(spoken)
            if r3.button("🗑️", key=f"pd_del_{d_loc}_{term}"):
                pdict.delete_entry(term, locale=d_loc)
                st.rerun()

    # ------------------------------------------------------------------
    # TAB 4: Dual-Language Subtitle Studio & Whisper QA
    # ------------------------------------------------------------------
    with tabs[3]:
        st.markdown("#### 📝 Whisper Dual-Language Subtitle Studio (Bangla + English)")
        backends = sub_eng.available_backends()
        st.dataframe(
            [
                {
                    "Backend": b["name"],
                    "Status": "✅ Available" if b["available"] else "⚪ Not Configured",
                    "Word Timestamps": "Yes" if b["word_timestamps"] else "No",
                    "Bengali (bn)": "Yes" if b["bn_supported"] else "No",
                }
                for b in backends
            ],
            width="stretch",
            hide_index=True,
        )

        # Browse existing hybrid projects to edit cues & inspect subtitle QA
        proj_files = sorted(hybrid_eng.videos_channels_root.glob("*/*/subtitles/word_timestamps.json"), reverse=True)
        if not proj_files:
            st.info("No Hybrid Studio subtitle projects yet. Generate a project in the **Render Studio** tab.")
        else:
            sel_wt = st.selectbox("Select Project Subtitles", proj_files, format_func=lambda p: f"{p.parents[2].name} / {p.parents[1].name}", key="sub_proj_sel")
            pdir = sel_wt.parents[1]
            wt_data = json.loads(sel_wt.read_text(encoding="utf-8"))
            qa_file = pdir / "subtitles" / "subtitle_quality_report.json"
            if qa_file.is_file():
                qa_d = json.loads(qa_file.read_text(encoding="utf-8"))
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("Subtitle QA Score", f"{qa_d.get('score', 0)}/100")
                m2.metric("WER", f"{qa_d.get('wer', 0.0):.3f}")
                m3.metric("CER", f"{qa_d.get('cer', 0.0):.3f}")
                m4.metric("Backend", qa_d.get("backend", ""))

            edit_lang = st.radio("Edit Track", ["bn", "en"], horizontal=True, key="sub_edit_lang")
            cues = wt_data.get(f"{edit_lang}_cues") or []
            if cues:
                cue_idx = st.selectbox("Select Cue", [c["index"] for c in cues], key="sub_cue_idx")
                cur_cue = next(c for c in cues if c["index"] == cue_idx)
                ce1, ce2 = st.columns(2)
                st_val = ce1.number_input("Start (sec)", value=float(cur_cue["start"]), step=0.1, key=f"sub_st_{cue_idx}_{edit_lang}")
                en_val = ce2.number_input("End (sec)", value=float(cur_cue["end"]), step=0.1, key=f"sub_en_{cue_idx}_{edit_lang}")
                txt_val = st.text_area("Subtitle Text", value=cur_cue["text"], height=80, key=f"sub_txt_{cue_idx}_{edit_lang}")
                if st.button("💾 Save Cue & Regenerate SRT/VTT/ASS", type="primary", key="sub_save_cue"):
                    res = sub_eng.update_subtitle_cue(pdir, language=edit_lang, cue_index=cue_idx, new_text=txt_val, new_start=st_val, new_end=en_val)
                    st.success(f"Updated `{edit_lang}` cue #{cue_idx} across SRT, VTT & ASS!")
                    st.rerun()

            # Download all generated subtitle tracks
            dcols = st.columns(3)
            for i, fname in enumerate(("subtitles.bn.srt", "subtitles.en.srt", "subtitles.bn.vtt", "subtitles.en.vtt", "subtitles.bn.ass", "subtitles.en.ass")):
                fp = pdir / "subtitles" / fname
                if fp.is_file():
                    dcols[i % 3].download_button(f"📥 {fname}", data=fp.read_bytes(), file_name=fname, key=f"dl_{fname}_{pdir.name}")

    # ------------------------------------------------------------------
    # TAB 5: HyperFrames + FFmpeg Hybrid Rendering Studio
    # ------------------------------------------------------------------
    with tabs[4]:
        from modules.video_production_core import DURATION_PRESETS_SEC, VIDEO_PRODUCTION_TYPES, plan_video_duration
        hf_info = detect_hyperframes_cli()
        ff_info = detect_ffmpeg_encoders(settings.ffmpeg_hwaccel)
        rc1, rc2, rc3, rc4 = st.columns(4)
        rc1.metric("HyperFrames CLI", f"v{hf_info['version']}" if hf_info["installed"] else "Adapter Mode")
        rc2.metric("Active Encoder", ff_info["preferred_encoder"])
        rc3.metric("HW Encoders", ", ".join(ff_info["hardware_encoders"]) or "CPU libx264")
        rc4.metric("Render Profiles", len(RENDER_PROFILES))

        st.markdown("#### 🎬 Produce Hybrid Video (Human Voice + Dual Subtitles + HyperFrames + FFmpeg)")
        hc1, hc2, hc3 = st.columns(3)
        h_channel = hc1.text_input("Channel Name", value="EdgeStudio", key="hyb_ch")
        h_title = hc2.text_input("Video Title", value="বাংলাদেশের ভবিষ্যৎ প্রযুক্তি বিপ্লব", key="hyb_title")
        h_locale = hc3.selectbox("Primary Language", ["bn-BD", "en-US", "en-GB", "en-AU"], key="hyb_locale")

        hc4, hc5, hc6 = st.columns(3)
        h_style = hc4.selectbox("Voice Style", list(NARRATION_STYLE_PRESETS.keys()), key="hyb_style")
        h_profiles = hc5.multiselect("Output Render Profiles", list(RENDER_PROFILES.keys()), default=["720p_preview"], key="hyb_profiles")
        h_burn = hc6.checkbox("Burn Styled ASS Subtitles", value=True, key="hyb_burn")

        hc7, hc8, hc9 = st.columns(3)
        h_vtype = hc7.selectbox("Video Production Type (17 Modes)", list(VIDEO_PRODUCTION_TYPES.keys()), key="hyb_vtype")
        h_dur_preset = hc8.selectbox("Target Duration", list(DURATION_PRESETS_SEC.keys()), index=5, key="hyb_dur_preset")
        h_custom_dur = hc9.number_input("Or Custom Duration (seconds, 0 = use preset)", min_value=0, max_value=7200, value=0, step=30, key="hyb_custom_dur")
        eff_dur_sec = int(h_custom_dur) if int(h_custom_dur) >= 10 else DURATION_PRESETS_SEC[h_dur_preset]
        dplan = plan_video_duration(eff_dur_sec, locale=h_locale, video_type=h_vtype)
        st.caption(
            f"⏱️ Duration Plan: **{eff_dur_sec}s ({eff_dur_sec/60:.1f} min)** · Target Words: **{dplan.target_word_count}** · "
            f"Recommended Scenes: **{dplan.scene_count}** · Aspect: **{dplan.recommended_aspect}**"
        )

        scenes_json_default = json.dumps(
            [
                {
                    "scene_id": "scene_01",
                    "section": "Hook",
                    "heading": "ভবিষ্যতের শুরু আজ থেকেই",
                    "on_screen_text": "২০২৭: এআই ও অটোমেশনের নতুন যুগ",
                    "narration": "২০২৭ সালে বাংলাদেশের প্রযুক্তি খাতে এক নীরব বিপ্লব ঘটে চলেছে।",
                    "motion_graphics": "title_card",
                },
                {
                    "scene_id": "scene_02",
                    "section": "Body",
                    "heading": "আধুনিক ক্রিয়েটর স্টুডিও",
                    "on_screen_text": "হাইপারফ্রেমস ও এফএফএমপেগ হাইব্রিড ইঞ্জিন",
                    "narration": "সঠিক কণ্ঠ, নির্ভুল বাংলা সাবটাইটেল আর নিখুঁত এডিটিং এখন এক প্ল্যাটফর্মেই সম্ভব।",
                    "motion_graphics": "stat_chart",
                    "stat_value": "98%",
                },
            ],
            ensure_ascii=False,
            indent=2,
        )
        scenes_text = st.text_area("Scenes Manifest (JSON)", value=scenes_json_default, height=220, key="hyb_scenes")

        if st.button("🚀 Produce Full Hybrid Video & Run FFprobe Verification", type="primary", key="hyb_run_btn"):
            try:
                parsed_scenes = json.loads(scenes_text)
                if not isinstance(parsed_scenes, list) or not parsed_scenes:
                    raise ValueError("Scenes JSON must be a non-empty list.")
                prog_bar = st.progress(0, text="Starting Hybrid Production Engine...")
                res = hybrid_eng.produce_hybrid_video(
                    channel_name=h_channel.strip() or "EdgeStudio",
                    project_id=f"proj_{int(time.time())}",
                    title=h_title.strip() or "Hybrid Studio Video",
                    scenes=parsed_scenes,
                    locale=h_locale,
                    style=h_style,
                    video_type=h_vtype,
                    target_duration_sec=eff_dur_sec,
                    use_year_month_library=True,
                    profiles=h_profiles or ["720p_preview"],
                    burn_subtitles=h_burn,
                    progress_callback=lambda pct, stg: prog_bar.progress(min(100, pct), text=f"Stage: {stg} ({pct}%)"),
                )
                st.session_state["hyb_last_result"] = res
                if res["ok"]:
                    st.success(f"✅ Hybrid Video Produced & Verified! Project folder: `{res['project_dir']}`")
                else:
                    st.warning("Production completed with QA warnings — inspect reports below.")
            except VoiceStageBlockedError as exc:
                st.error(f"⛔ Voice Stage Blocked: {exc.reason}")
            except Exception as exc:
                st.error(f"Hybrid render failed: {exc}")

        last_hyb = st.session_state.get("hyb_last_result")
        if last_hyb:
            for pid, rinfo in (last_hyb.get("renders") or {}).items():
                vp = Path(rinfo.get("video_path", ""))
                if vp.is_file():
                    st.markdown(f"**Rendered Output (`{pid}` — QA Score {rinfo['qa']['score']}/100, Encoder: `{rinfo['encoder']}`):**")
                    st.video(str(vp))
                    with st.expander(f"📋 FFprobe & Render Quality Report ({pid})"):
                        st.json(rinfo["qa"])

    # ------------------------------------------------------------------
    # TAB 6: Mandatory Facebook Manual Approval Queue
    # ------------------------------------------------------------------
    with tabs[5]:
        from modules.fb_approval_gateway import FacebookManualApprovalGateway

        fb_gw = FacebookManualApprovalGateway(settings)
        st.markdown("#### 📘 Facebook Video Manual Approval Queue (Mandatory Backend Restriction)")
        st.info(
            "Facebook-এ কোনো ভিডিও বা Reel কখনোই স্বয়ংক্রিয়ভাবে আপলোড হবে না। প্রতিটি ভিডিওর সঠিক ভার্সন (SHA-256) ও টার্গেট পেজ যাচাই করে "
            "আপনি সরাসরি **Approve** করলেই কেবল আপলোড অনুমোদিত হবে। (Messenger ও Comment অটো-রিপ্লাই আগের মতোই সচল থাকবে।)"
        )
        queue_items = fb_gw.list_queue(limit=50)
        if not queue_items:
            st.caption("No videos currently awaiting Facebook approval.")
        else:
            for item in queue_items:
                with st.container(border=True):
                    st.markdown(f"**{item['title']}** — Status: `{item['status']}` · Page: `{item['target_page_id']}`")
                    st.caption(f"Approval ID: `{item['approval_id']}` · SHA-256: `{item['video_sha256'][:16]}...` · File: `{item['video_path']}`")
                    if Path(item["video_path"]).is_file():
                        st.video(item["video_path"])
                    if item["status"] == "PENDING_APPROVAL":
                        b1, b2 = st.columns(2)
                        if b1.button("✅ Approve Exact Video for Facebook", type="primary", key=f"fb_ok_{item['approval_id']}"):
                            fb_gw.approve(item["approval_id"], approved_by="owner")
                            st.success(f"Approved `{item['approval_id']}`!")
                            st.rerun()
                        if b2.button("❌ Reject", key=f"fb_no_{item['approval_id']}"):
                            fb_gw.reject(item["approval_id"], reason="Owner rejected from dashboard")
                            st.warning(f"Rejected `{item['approval_id']}`")
                            st.rerun()

    # ------------------------------------------------------------------
    # TAB 7: Voice & Hybrid Render Provider Keys
    # ------------------------------------------------------------------
    with tabs[6]:
        st.markdown("#### 🔑 Premium & Local Voice Engine API Configuration")
        if save_env_fn is None:
            st.info("Configure these environment variables in `.env` or Settings.")
        else:
            with st.form("voice_render_env_form"):
                kc1, kc2 = st.columns(2)
                vm = kc1.selectbox("Default VOICE_ENGINE_MODE", list(VOICE_MODES.keys()), index=list(VOICE_MODES.keys()).index(settings.voice_engine_mode) if settings.voice_engine_mode in VOICE_MODES else 4)
                hw = kc2.selectbox("FFMPEG_HWACCEL", ["auto", "cpu", "h264_nvenc", "h264_videotoolbox", "h264_qsv", "h264_vaapi"], index=0)
                el_key = st.text_input("ELEVENLABS_API_KEY", value=settings.elevenlabs_api_key, type="password")
                el_vid = st.text_input("ELEVENLABS_VOICE_ID", value=settings.elevenlabs_voice_id)
                az_key = st.text_input("AZURE_SPEECH_KEY", value=settings.azure_speech_key, type="password")
                az_reg = st.text_input("AZURE_SPEECH_REGION", value=settings.azure_speech_region)
                gc_key = st.text_input("GOOGLE_CLOUD_TTS_KEY", value=settings.google_cloud_tts_key, type="password")
                ca_key = st.text_input("CARTESIA_API_KEY", value=settings.cartesia_api_key, type="password")
                ko_url = st.text_input("KOKORO_TTS_URL (Local)", value=settings.kokoro_tts_url)
                pi_path = st.text_input("PIPER_MODEL_PATH (Local .onnx)", value=settings.piper_model_path)
                if st.form_submit_button("💾 Save Voice & Render Settings", type="primary"):
                    save_env_fn(
                        {
                            "VOICE_ENGINE_MODE": vm,
                            "FFMPEG_HWACCEL": hw,
                            "ELEVENLABS_API_KEY": el_key.strip(),
                            "ELEVENLABS_VOICE_ID": el_vid.strip(),
                            "AZURE_SPEECH_KEY": az_key.strip(),
                            "AZURE_SPEECH_REGION": az_reg.strip(),
                            "GOOGLE_CLOUD_TTS_KEY": gc_key.strip(),
                            "CARTESIA_API_KEY": ca_key.strip(),
                            "KOKORO_TTS_URL": ko_url.strip(),
                            "PIPER_MODEL_PATH": pi_path.strip(),
                        }
                    )
                    st.success("✅ Saved Voice & Hybrid Render settings!")
                    st.rerun()
