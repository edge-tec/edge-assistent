"""Real-Time Central Task Manager, File Explorer, Version Control, Smart YouTube Project Editor, CRON Scheduler, Backup & Audit Hub."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

from config.settings import Settings
from modules.provider_failover import ProviderFailoverManager
from modules.storage_manager import PermanentStorageManager
from modules.task_engine import PersistentTaskEngine
from modules.task_scheduler import PersistentTaskScheduler
from ui.automation_learning import panel, learning_option


def _render_live_panel(settings: Settings) -> None:
    eng = PersistentTaskEngine(settings)
    sm = PermanentStorageManager(settings)
    sched = PersistentTaskScheduler(settings, task_engine=eng)
    summary = eng.dashboard_summary()
    tasks = eng.list_tasks(limit=200)
    res = summary["resources"]
    prov = summary["providers"]
    emerg = summary["emergency_stop"]

    # Emergency Stop Banner & Toggle
    em_c1, em_c2 = st.columns([3, 1], vertical_alignment="center")
    with em_c1:
        if emerg["active"]:
            st.error(f"🛑 EMERGENCY STOP ACTIVE — {emerg.get('reason') or 'All background task claiming halted.'}")
        else:
            st.success(
                f"🟢 Persistent Multi-Queue Engine Active · Active AI: **{prov['active_provider']}** "
                f"· Backups: `{', '.join(prov['backup_providers']) or 'none'}`"
            )
    with em_c2:
        if emerg["active"]:
            if st.button("✅ Clear Emergency Stop", type="primary", width="stretch", key="clear_emerg_btn"):
                eng.set_emergency_stop(False, "Cleared by owner")
                st.rerun()
        else:
            if st.button("🛑 Emergency Stop", width="stretch", key="set_emerg_btn"):
                eng.set_emergency_stop(True, "Manual owner emergency stop")
                st.rerun()

    # Real-Time Category Counters
    k1, k2, k3, k4, k5, k6, k7 = st.columns(7)
    k1.metric("All Tasks", summary["total"])
    k2.metric("Running", summary["active"])
    k3.metric("Pending/Queued", summary["pending"])
    k4.metric("Rendering", summary["rendering"])
    k5.metric("Recovering", summary["recovering"] + summary["retrying"])
    k6.metric("Waiting/Paused", summary["waiting"])
    k7.metric("Completed", summary["completed"])

    # Live Hardware Resource & Storage Monitor
    usage = sm.storage_usage_summary()
    r1, r2, r3, r4, r5 = st.columns(5)
    r1.metric("CPU", f"{res['cpu_pct']}% ({res['cpu_cores']}c)")
    r2.metric("RAM", f"{res['ram_pct']}%")
    r3.metric("Disk Free", f"{res['disk_free_gb']} GB")
    r4.metric("Managed Storage", f"{usage['total_mb']} MB")
    r5.metric("Live Workers", len(summary["workers"]))

    sh1, sh2 = st.columns([1.2, 2.8], vertical_alignment="center")
    with sh1:
        if st.button("🩺 Run Self-Heal Sweep", width="stretch", key="run_self_heal_now"):
            healed = eng.self_heal_cycle()
            st.toast(f"Self-Heal: {healed}")
            st.rerun()
    with sh2:
        st.caption("Live 3s real-time updates (+ SSE `/tasks/stream`). All tasks, schedules & backups continue 24/7 even when browser is closed.")

    st.divider()
    tabs = st.tabs([
        "📋 Task Manager",
        "📅 Schedules & Calendar",
        "📁 File Explorer & Versions",
        "🎬 Smart Project Editor",
        "⚡ API Credits & Failover",
        "💾 Backups & Audit",
    ])

    # ------------------------------------------------------------------
    # TAB 1: Universal Task Manager (Search, Filter, Edit, Subtasks, Export)
    # ------------------------------------------------------------------
    with tabs[0]:
        f1, f2, f3 = st.columns([1.5, 1.0, 1.0])
        with f1:
            q_search = st.text_input("Search tasks (ID, name, instructions)", key="tm_search")
        with f2:
            st_filter = st.selectbox(
                "View / Status",
                ["All", "Running", "Queued", "Paused", "Recovering", "Waiting", "Completed", "Cancelled", "ARCHIVED"],
                key="tm_status_filter",
            )
        with f3:
            q_filter = st.selectbox("Queue", ["All", "rendering", "research", "ai_generation", "publishing", "general"], key="tm_q_filter")

        filtered = tasks
        if st_filter != "All":
            if st_filter == "Running":
                filtered = [t for t in filtered if t["status"] in ("Running", "Processing", "Rendering", "Validating", "Switching API", "RUNNING")]
            elif st_filter == "Waiting":
                filtered = [t for t in filtered if "Waiting" in t["status"] or "WAITING" in t["status"] or t["status"] in ("BLOCKED", "FAILED")]
            else:
                filtered = [t for t in filtered if t["status"].lower() == st_filter.lower()]
        if q_filter != "All":
            filtered = [t for t in filtered if t["queue_name"] == q_filter]
        if q_search.strip():
            ql = q_search.strip().lower()
            filtered = [t for t in filtered if ql in t["task_id"].lower() or ql in (t.get("task_name") or "").lower() or ql in t["instructions"].lower()]

        if not filtered:
            st.info("No matching tasks in this view.")
        else:
            for t in filtered[:40]:
                tid = t["task_id"]
                pct = float(t.get("progress_pct") or 0.0)
                st_lbl = t["status"]
                title_txt = t.get("task_name") or t["instructions"][:65]
                head = f"**{tid}** · `{st_lbl}` · **{pct:.0f}%** · [{t['queue_name']}] P{t['priority']} · {title_txt}"
                with st.expander(head, expanded=(st_lbl in ("Running", "Processing", "Rendering", "Recovering", "Switching API"))):
                    st.progress(min(1.0, max(0.0, pct / 100.0)), text=f"Stage: {t['current_stage']} | AI: {t['active_provider'] or '-'} | Retries: {t['retry_count']}")
                    if t.get("last_error"):
                        st.warning(f"Error / Recovery: {t['last_error']}")

                    if st_lbl == "Completed" and t["task_type"] in ("ai_generation", "learning_digest"):
                        result = json.loads(t["assets_json"] or "{}")
                        if t["task_type"] == "learning_digest":
                            st.json(result)
                        elif result.get("text"):
                            st.text(result["text"])
                            if result.get("learning"):
                                st.caption("এই কাজে ব্যবহৃত শেখার তথ্য")
                                st.json(result["learning"])

                    # Action Controls
                    b1, b2, b3, b4, b5, b6 = st.columns(6)
                    if b1.button("▶ Resume", key=f"t_res_{tid}", width="stretch"):
                        eng.control_task(tid, "resume"); st.rerun()
                    if b2.button("⏸ Pause", key=f"t_pau_{tid}", width="stretch"):
                        eng.control_task(tid, "pause"); st.rerun()
                    if b3.button("🔁 Retry", key=f"t_ret_{tid}", width="stretch"):
                        eng.control_task(tid, "retry"); st.rerun()
                    if b4.button("📄 Duplicate", key=f"t_dup_{tid}", width="stretch"):
                        eng.duplicate_task(tid); st.rerun()
                    if b5.button("📦 Archive", key=f"t_arc_{tid}", width="stretch"):
                        eng.archive_task(tid); st.rerun()
                    if b6.button("✖ Cancel", key=f"t_can_{tid}", width="stretch"):
                        eng.control_task(tid, "cancel"); st.rerun()

                    # Inline Safe Task Editor (creates revision if already Completed!)
                    with st.popover("✏️ Edit Task Details / Priority / Model"):
                        ed_name = st.text_input("Task Name", value=t.get("task_name") or "", key=f"ed_n_{tid}")
                        ed_inst = st.text_area("Instructions", value=t["instructions"], height=75, key=f"ed_i_{tid}")
                        ed_pri = st.number_input("Priority (1-100)", 1, 100, int(t["priority"]), key=f"ed_p_{tid}")
                        ed_mod = st.text_input("Assigned AI Model", value=t.get("assigned_model") or "", key=f"ed_m_{tid}")
                        if st.button("Save Task Edits", key=f"ed_sv_{tid}", type="primary"):
                            res_ed = eng.edit_task(tid, {"task_name": ed_name, "instructions": ed_inst, "priority": int(ed_pri), "assigned_model": ed_mod})
                            st.success(f"Saved ({res_ed['mode']})")
                            st.rerun()

                    # Export Task JSON & Output Download
                    exp_col1, exp_col2 = st.columns(2)
                    with exp_col1:
                        st.download_button(
                            "⬇ Export Task JSON",
                            data=json.dumps(eng.export_task_data(tid), ensure_ascii=False, indent=2),
                            file_name=f"{tid}_export.json",
                            mime="application/json",
                            key=f"t_exp_{tid}",
                        )
                    out_p = Path(t["output_path"]) if t.get("output_path") else None
                    if out_p and out_p.is_file():
                        with exp_col2:
                            st.download_button("⬇ Download Output", data=out_p.read_bytes(), file_name=out_p.name, key=f"t_dl_{tid}")
                        if out_p.suffix.lower() == ".mp4":
                            st.video(str(out_p))

                    # Subtask Tree, Logs & Checkpoints
                    sub_tree = eng.get_subtask_tree(tid)
                    if sub_tree["total_subtasks"]:
                        st.markdown(f"**Subtask Dependency Tree ({sub_tree['completed_subtasks']}/{sub_tree['total_subtasks']} · {sub_tree['progress_pct']}%)**")
                        st.dataframe(
                            [{"ID": s["task_id"], "Step": s["task_name"], "Status": s["status"], "Progress": f"{s['progress_pct']}%"} for s in sub_tree["subtasks"]],
                            width="stretch", hide_index=True,
                        )
                    c_log, c_cp = st.columns(2)
                    with c_log:
                        st.markdown("**Execution Logs**")
                        for lg in eng.get_logs(tid, limit=10):
                            st.caption(f"[{lg['created_at']}] {lg['level']} ({lg['stage']}): {lg['message']}")
                    with c_cp:
                        st.markdown("**Checkpoints**")
                        cps = eng.get_checkpoints(tid)
                        if cps:
                            st.json({k: v.get("artifact_path") or "verified" for k, v in cps.items()})
                        else:
                            st.caption("No checkpoints yet.")

    # ------------------------------------------------------------------
    # TAB 2: Persistent Recurring & CRON Schedules + Task Calendar
    # ------------------------------------------------------------------
    with tabs[1]:
        st.markdown("#### ➕ Create Persistent Recurring / CRON Schedule (Runs 24/7 Headless)")
        with st.form("create_persist_schedule_form", clear_on_submit=True):
            sc1, sc2, sc3 = st.columns(3)
            s_name = sc1.text_input("Schedule Name", placeholder="Daily Tech Documentary")
            s_type = sc2.selectbox("Recurrence", ["daily", "weekly", "monthly", "interval", "cron", "once"])
            s_spec = sc3.text_input("Spec (HH:MM / minutes / 5-field CRON / ISO)", value="09:00")
            sc4, sc5 = st.columns([1, 2])
            s_task_type = sc4.selectbox("Task Type", ["video_production", "research", "ai_generation", "facebook_automation"])
            s_instr = sc5.text_input("Instructions / Topic", placeholder="Auto-research trending tech topic and produce video")
            st.caption("স্থানীয় সময় · Daily 08:00 · Weekly 1 08:00 (সোমবার=1) · Monthly 31 08:00 · Interval মিনিট · Once YYYY-MM-DDTHH:MM")
            learning = learning_option("schedule_learning")
            policy = st.selectbox("দুই মিনিটের বেশি দেরি হলে",["run_once","skip"],
                format_func=lambda p:"একবার চালান" if p=="run_once" else "বাদ দিন")
            if st.form_submit_button("📅 Save Persistent Schedule", type="primary", width="stretch"):
                try:
                    sched.create_schedule(name=s_name,schedule_type=s_type,schedule_spec=s_spec,
                        task_type=s_task_type,instructions=s_instr,missed_policy=policy,
                        queue_name={"video_production":"rendering","research":"research",
                                    "ai_generation":"ai_generation"}.get(s_task_type,"general"),
                        config={"learning_profile":learning if s_task_type=="ai_generation" else "",
                                "publish_youtube":False})
                except (ValueError,OverflowError):
                    st.error("নাম, নির্দেশনা ও সময়ের ফরম্যাট যাচাই করুন।")
                else:
                    st.rerun()

        scheds = sched.list_schedules()
        if scheds:
            st.markdown("#### Active Schedules & Calendar")
            for sc in scheds:
                nxt_str = datetime.fromtimestamp(sc["next_run_at"]).strftime("%Y-%m-%d %H:%M") if sc["next_run_at"] else "Done"
                r_c1, r_c2, r_c3 = st.columns([3, 1, 1], vertical_alignment="center")
                r_c1.markdown(f"**{sc['name']}** (`{sc['schedule_type']}`: `{sc['schedule_spec']}`) · Next: `{nxt_str}` · Runs: `{sc['run_count']}`")
                if r_c2.button("Pause" if sc["enabled"] else "Enable", key=f"sc_tog_{sc['schedule_id']}", width="stretch"):
                    sched.toggle_schedule(sc["schedule_id"], not bool(sc["enabled"])); st.rerun()
                if r_c3.button("Delete", key=f"sc_del_{sc['schedule_id']}", width="stretch"):
                    sched.delete_schedule(sc["schedule_id"]); st.rerun()
        else:
            st.info("No recurring schedules saved yet.")

    # ------------------------------------------------------------------
    # TAB 3: Real-Time Generated File Explorer & Version Control
    # ------------------------------------------------------------------
    with tabs[2]:
        st.markdown(f"#### 📁 Permanent File Manager (`storage/` + `videos/channels/` · {usage['total_mb']} MB used)")
        fq = st.text_input("Search managed files", placeholder="script.txt, seo.json, .mp4, .srt...", key="fm_search")
        mfiles = sm.list_managed_files(query=fq.strip(), limit=100)
        if not mfiles:
            st.info("No registered managed files yet. Files created by tasks & projects appear here automatically with SHA-256 checksums.")
        else:
            for mf in mfiles[:30]:
                fp = Path(mf["file_path"])
                with st.expander(f"📄 {mf['file_name']} · v{mf['version_number']} · {mf['file_size']:,}B · `{mf['integrity_status']}`", expanded=False):
                    st.caption(f"Path: `{fp}` | SHA-256: `{mf['sha256_checksum'][:16]}...` | Task: `{mf['task_id']}` | Project: `{mf['project_id']}`")
                    if fp.is_file():
                        ext = fp.suffix.lower()
                        if ext == ".mp4":
                            st.video(str(fp))
                        elif ext in (".mp3", ".wav"):
                            st.audio(str(fp))
                        elif ext in (".png", ".jpg", ".jpeg", ".webp"):
                            st.image(str(fp), width=420)
                        elif ext in (".txt", ".md", ".json", ".srt", ".vtt"):
                            cur_txt = fp.read_text(encoding="utf-8", errors="replace")
                            new_txt = st.text_area("Edit file (auto-versions previous copy)", value=cur_txt, height=160, key=f"fe_ed_{mf['file_id']}")
                            if st.button("💾 Save New Version", key=f"fe_sv_{mf['file_id']}"):
                                sm.save_versioned_file(fp, new_txt, task_id=mf["task_id"], project_id=mf["project_id"], change_note="Inline File Explorer edit")
                                eng.record_audit("file_modified", source="owner", task_id=mf["task_id"], resource=str(fp))
                                st.success("Saved new version! Previous version preserved.")
                                st.rerun()
                        st.download_button("⬇ Download File", data=fp.read_bytes(), file_name=fp.name, key=f"fe_dl_{mf['file_id']}")
                    vers = sm.list_versions(fp) if fp.exists() else []
                    if vers:
                        st.markdown("**Version History**")
                        for v in vers[:8]:
                            vc1, vc2 = st.columns([3, 1])
                            vc1.caption(f"v{v['version_number']} · {v['created_at']} · {v['change_note']} ({v['modified_by']})")
                            if vc2.button("↩ Restore", key=f"fe_rst_{v['id']}", width="stretch"):
                                sm.restore_version(fp, v["id"])
                                eng.record_audit("version_restored", source="owner", resource=str(fp), details=f"Restored v{v['version_number']}")
                                st.success(f"Restored v{v['version_number']}!")
                                st.rerun()

    # ------------------------------------------------------------------
    # TAB 4: Smart Dependency-Aware YouTube Project Editor
    # ------------------------------------------------------------------
    with tabs[3]:
        st.markdown("#### 🎬 Smart YouTube Project Editor (Selective Stage Regeneration)")
        st.caption("Editing Title/SEO/Tags updates metadata ONLY (0 video re-render). Editing Script/Narration invalidates only affected downstream stages. Never auto-republishes.")
        proj_dirs = [p for p in sm.videos_root.glob("*/*/*") if p.is_dir()]
        if not proj_dirs:
            st.info("No video projects in `videos/channels/` yet. Create a video task to edit projects here.")
        else:
            sel_p = st.selectbox("Select Video Project", proj_dirs, format_func=lambda p: "/".join(p.parts[-3:]), key="spe_sel")
            if sel_p:
                seo_p = sel_p / "metadata" / "seo.json"
                seo_cur = json.loads(seo_p.read_text(encoding="utf-8")) if seo_p.is_file() else {}
                sc_p = sel_p / "scripts" / "script.txt"
                sc_cur = sc_p.read_text(encoding="utf-8") if sc_p.is_file() else ""
                with st.form("smart_yt_proj_edit_form"):
                    e_title = st.text_input("Video Title (SEO only — no re-render)", value=str(seo_cur.get("title") or ""))
                    e_desc = st.text_area("Description (SEO only)", value=str(seo_cur.get("description") or ""), height=80)
                    e_tags = st.text_input("Tags (comma-separated, SEO only)", value=", ".join(seo_cur.get("tags") or []))
                    e_script = st.text_area("Script / Narration (re-renders voice & video if changed)", value=sc_cur, height=120)
                    if st.form_submit_button("💾 Apply Smart Project Edits", type="primary"):
                        upd: dict[str, Any] = {}
                        if e_title != str(seo_cur.get("title") or ""):
                            upd["title"] = e_title
                        if e_desc != str(seo_cur.get("description") or ""):
                            upd["description"] = e_desc
                        new_tags = [x.strip() for x in e_tags.split(",") if x.strip()]
                        if new_tags != (seo_cur.get("tags") or []):
                            upd["tags"] = new_tags
                        if e_script != sc_cur:
                            upd["script"] = e_script
                        if upd:
                            eres = sm.edit_youtube_project(sel_p, upd, project_id=sel_p.name)
                            st.success(f"Saved! Affected stages: `{eres['stages_to_regenerate']}` | Needs video re-render: `{eres['needs_video_render']}`")
                        else:
                            st.info("No fields changed.")

    # ------------------------------------------------------------------
    # TAB 5: API Credits, Health Scores & Failover History
    # ------------------------------------------------------------------
    with tabs[4]:
        st.markdown(f"**Daily Spend Cap:** `${prov['daily_budget_usd']:.2f}` | **Monthly Spend Cap:** `${prov['monthly_budget_usd']:.2f}`")
        for p in prov["providers"]:
            pc1, pc2, pc3, pc4, pc5 = st.columns([1.8, 1.0, 1.2, 1.2, 1.0], vertical_alignment="center")
            pc1.markdown(f"{'🟢' if p['available'] else '🔴'} **{p['label']}** (`{p['model']}`)")
            pc2.metric("Health", f"{p['health_score']:.0f}/100")
            pc3.caption(f"Today: {p['daily_requests']} (${p['daily_cost_usd']:.4f})\nMonth: {p['monthly_requests']} (${p['monthly_cost_usd']:.4f})")
            pc4.caption(f"Status: `{p['status']}`\n{p['last_error'][:70] if p['last_error'] else 'OK'}")
            with pc5:
                if not p["available"] and st.button("Reset", key=f"rst_prov_{p['provider_id']}", width="stretch"):
                    ProviderFailoverManager(settings).reset_provider(p["provider_id"]); st.rerun()
        if prov["failover_history"]:
            st.markdown("#### Failover Events")
            st.dataframe(prov["failover_history"], width="stretch", hide_index=True)

    # ------------------------------------------------------------------
    # TAB 6: Verified Backups, Disaster Recovery & Persistent Audit Logs
    # ------------------------------------------------------------------
    with tabs[5]:
        bc1, bc2 = st.columns([1, 2])
        with bc1:
            if st.button("💾 Create Verified Backup Now", type="primary", width="stretch", key="create_bkp_btn"):
                with st.spinner("Creating SHA-256 verified backup..."):
                    bres = sm.create_verified_backup(include_videos=False)
                    eng.record_audit("backup_created", source="owner", resource=bres["backup_id"], details=f"{bres['file_count']} files verified")
                st.success(f"✅ Verified backup `{bres['backup_id']}` ({bres['file_count']} files, SHA-256 OK)")
                st.rerun()
        bkps = sm.list_backups(limit=15)
        if bkps:
            for b in bkps:
                rc1, rc2 = st.columns([3.2, 1], vertical_alignment="center")
                rc1.caption(f"📦 **{b['backup_id']}** · {b['created_at']} · {b['file_count']} files · {b['size_bytes']:,}B · SHA-256 `{b['sha256_checksum'][:14]}...`")
                if rc2.button("↩ Restore", key=f"bkp_rst_{b['backup_id']}", width="stretch"):
                    rres = sm.restore_backup(b["backup_id"], restore_db=False)
                    eng.record_audit("backup_restored", source="owner", resource=b["backup_id"], details=f"Restored {rres['restored_count']} files")
                    st.success(f"Restored {rres['restored_count']} files from {b['backup_id']}!")

        st.divider()
        st.markdown("#### 📜 Persistent Audit Logs (Secret-Redacted)")
        alogs = eng.list_audit_logs(limit=40)
        if alogs:
            st.dataframe(alogs, width="stretch", hide_index=True)
        else:
            st.caption("No audit events recorded yet.")


def render_task_center(settings: Settings) -> None:
    """Render the unified real-time Task Manager, File Explorer, Project Editor, Scheduler & Backup Hub."""
    st.subheader(":material/hub: Central Persistent Task, Storage, Schedule & Recovery Hub")

    panel(settings)
    from ui.computer_control import render as computer_panel
    computer_panel(settings)
    from ui.work_planner import render
    render(settings)
    with st.expander("➕ Assign New Persistent Parallel Task (Zero Blocking)", expanded=False):
        with st.form("submit_autonomous_task_form", clear_on_submit=True):
            fc1, fc2, fc3 = st.columns([1.4, 1.0, 0.8])
            with fc1:
                t_type = st.selectbox(
                    "Task Type",
                    ["video_production", "research", "ai_generation", "facebook_automation"],
                    format_func=lambda x: {
                        "video_production": "🎬 26-Stage Recoverable Video Production",
                        "research": "🔍 Autonomous Topic & Competitor Research",
                        "ai_generation": "🧠 Multi-API Failover AI Task",
                        "facebook_automation": "📘 Facebook Page 24/7 Sync & Reply",
                    }.get(x, x),
                )
            with fc2:
                t_channel = st.text_input("Channel Name", value="Main Channel")
            with fc3:
                t_prio = st.number_input("Priority (1-100)", min_value=1, max_value=100, value=60)
            t_instr = st.text_input("Instructions / Topic", placeholder="e.g., Documentary on Bangladesh Smart Tech 2027")
            profile = learning_option("task_learning")
            c_sub1, c_sub2 = st.columns(2)
            t_pub = c_sub1.checkbox("Auto-publish to YouTube after validation", value=False)
            t_subtasks = c_sub2.checkbox("Auto-create 23 structured YouTube subtasks", value=True)
            if st.form_submit_button("🚀 Queue Task Immediately", type="primary", width="stretch"):
                if t_instr.strip():
                    qmap = {"video_production": "rendering", "research": "research", "ai_generation": "ai_generation", "facebook_automation": "general"}
                    eng = PersistentTaskEngine(settings)
                    created = eng.create_task(
                        task_type=t_type,
                        instructions=t_instr.strip(),
                        queue_name=qmap.get(t_type, "general"),
                        priority=int(t_prio),
                        config={"learning_profile": profile if t_type=="ai_generation" else "", "channel_name": t_channel.strip() or "Main Channel", "topic": t_instr.strip(), "publish_youtube": t_pub},
                    )
                    if t_type == "video_production" and t_subtasks:
                        eng.create_subtasks(created["task_id"])
                    eng.record_audit("task_created", source="dashboard", task_id=created["task_id"], details=t_instr.strip()[:160])
                    st.success(f"✅ Accepted: `{created['task_id']}` (Queue: `{created['queue_name']}`)")
                else:
                    st.warning("Enter task instructions or a topic first.")

    if hasattr(st, "fragment"):
        @st.fragment(run_every=3)
        def _live_fragment() -> None:
            _render_live_panel(settings)
        _live_fragment()
    else:
        _render_live_panel(settings)
