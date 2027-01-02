"""Real-Time Central Task Management, Self-Healing & Multi-API Credit/Quota Dashboard."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import streamlit as st

from config.settings import Settings
from modules.provider_failover import ProviderFailoverManager
from modules.task_engine import PersistentTaskEngine


def _render_live_panel(settings: Settings) -> None:
    eng = PersistentTaskEngine(settings)
    summary = eng.dashboard_summary()
    tasks = eng.list_tasks(limit=100)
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
                f"🟢 Autonomous Multi-Queue Engine Active · Active AI: **{prov['active_provider']}** "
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

    # KPI Cards
    k1, k2, k3, k4, k5, k6, k7 = st.columns(7)
    k1.metric("Total", summary["total"])
    k2.metric("Active", summary["active"])
    k3.metric("Pending", summary["pending"])
    k4.metric("Rendering", summary["rendering"])
    k5.metric("Recovering", summary["recovering"] + summary["retrying"])
    k6.metric("Waiting", summary["waiting"])
    k7.metric("Completed", summary["completed"])

    # Live Hardware Resource & Worker Health Strip
    r1, r2, r3, r4, r5 = st.columns(5)
    r1.metric("CPU Usage", f"{res['cpu_pct']}% ({res['cpu_cores']}c)")
    r2.metric("RAM Usage", f"{res['ram_pct']}%")
    r3.metric("Disk Free", f"{res['disk_free_gb']} GB")
    r4.metric("GPU", "NVIDIA Ready" if res["gpu_available"] else "CPU libx264")
    r5.metric("Live Workers", len(summary["workers"]))

    # Quick Self-Heal Trigger
    sh1, sh2 = st.columns([1.2, 2.8], vertical_alignment="center")
    with sh1:
        if st.button("🩺 Run Self-Heal Sweep Now", width="stretch", key="run_self_heal_now"):
            healed = eng.self_heal_cycle()
            st.toast(f"Self-Heal complete: {healed}")
            st.rerun()
    with sh2:
        st.caption("Dashboard auto-refreshes every 3 seconds without manual reload. Tasks keep running 24/7 even when browser is closed.")

    st.divider()
    tab_tasks, tab_providers, tab_notifs = st.tabs([
        "📋 Tasks & Live Controls",
        "⚡ API Credits, Health & Failover",
        "🔔 Alerts & Worker Heartbeats",
    ])

    with tab_tasks:
        if not tasks:
            st.info("No autonomous tasks queued yet. Submit a video, research, or AI task above.")
        else:
            for t in tasks[:40]:
                tid = t["task_id"]
                pct = float(t.get("progress_pct") or 0.0)
                st_lbl = t["status"]
                head = f"**{tid}** · `{st_lbl}` · **{pct:.0f}%** · [{t['queue_name']}] P{t['priority']} · {t['instructions'][:70]}"
                with st.expander(head, expanded=(st_lbl in ("Running", "Processing", "Rendering", "Recovering", "Switching API"))):
                    st.progress(min(1.0, max(0.0, pct / 100.0)), text=f"Stage: {t['current_stage']} | Active AI: {t['active_provider'] or '-'} | Retries: {t['retry_count']}")
                    if t.get("last_error"):
                        st.warning(f"Last Error / Recovery Note: {t['last_error']}")

                    # Controls: Start/Resume, Pause, Retry, Cancel, Priority
                    b1, b2, b3, b4, b5 = st.columns([1, 1, 1, 1, 1.4])
                    with b1:
                        if st.button("▶ Start/Resume", key=f"t_res_{tid}", width="stretch"):
                            eng.control_task(tid, "resume")
                            st.rerun()
                    with b2:
                        if st.button("⏸ Pause", key=f"t_pau_{tid}", width="stretch"):
                            eng.control_task(tid, "pause")
                            st.rerun()
                    with b3:
                        if st.button("🔁 Retry", key=f"t_ret_{tid}", width="stretch"):
                            eng.control_task(tid, "retry")
                            st.rerun()
                    with b4:
                        if st.button("✖ Cancel", key=f"t_can_{tid}", width="stretch"):
                            eng.control_task(tid, "cancel")
                            st.rerun()
                    with b5:
                        new_p = st.number_input("Priority", min_value=1, max_value=100, value=int(t["priority"]), key=f"t_pri_v_{tid}", label_visibility="collapsed")
                        if int(new_p) != int(t["priority"]):
                            eng.control_task(tid, "priority", priority=int(new_p))
                            st.rerun()

                    # Output Preview & Download
                    out_p = Path(t["output_path"]) if t.get("output_path") else None
                    if out_p and out_p.is_file():
                        st.caption(f"📁 Output: `{out_p}`")
                        if out_p.suffix.lower() == ".mp4":
                            st.video(str(out_p))
                        st.download_button(
                            "⬇ Download Output",
                            data=out_p.read_bytes(),
                            file_name=out_p.name,
                            key=f"t_dl_{tid}",
                        )

                    c_log, c_cp = st.columns(2)
                    with c_log:
                        st.markdown("**Execution Logs**")
                        logs = eng.get_logs(tid, limit=12)
                        for lg in logs:
                            st.caption(f"[{lg['created_at']}] {lg['level']} ({lg['stage']}): {lg['message']}")
                    with c_cp:
                        st.markdown("**Saved Checkpoints**")
                        cps = eng.get_checkpoints(tid)
                        if cps:
                            st.json({k: v.get("artifact_path") or "verified" for k, v in cps.items()})
                        else:
                            st.caption("No checkpoints recorded yet.")

    with tab_providers:
        st.markdown(f"**Daily Budget Limit:** `${prov['daily_budget_usd']:.2f}` | **Monthly Budget Limit:** `${prov['monthly_budget_usd']:.2f}`")
        if not prov["providers"]:
            st.warning("No AI providers configured yet. Add API keys in AI Engines & Failover.")
        else:
            for p in prov["providers"]:
                pc1, pc2, pc3, pc4, pc5 = st.columns([1.8, 1.0, 1.2, 1.2, 1.0], vertical_alignment="center")
                icon = "🟢" if p["available"] else "🔴"
                pc1.markdown(f"{icon} **{p['label']}** (`{p['model']}`)")
                pc2.metric("Health", f"{p['health_score']:.0f}/100")
                pc3.caption(f"Today: {p['daily_requests']} req (${p['daily_cost_usd']:.4f})\nMonth: {p['monthly_requests']} req (${p['monthly_cost_usd']:.4f})")
                pc4.caption(f"Status: `{p['status']}`\n{p['last_error'][:70] if p['last_error'] else 'OK'}")
                with pc5:
                    if not p["available"]:
                        if st.button("Reset", key=f"rst_prov_{p['provider_id']}", width="stretch"):
                            ProviderFailoverManager(settings).reset_provider(p["provider_id"])
                            st.rerun()

        st.markdown("#### Automatic Failover History")
        if prov["failover_history"]:
            st.dataframe(prov["failover_history"], width="stretch", hide_index=True)
        else:
            st.caption("No automatic provider failovers recorded yet.")

    with tab_notifs:
        st.markdown("#### Active Background Workers")
        if summary["workers"]:
            st.dataframe(summary["workers"], width="stretch", hide_index=True)
        else:
            st.info("No worker heartbeats recorded yet (ensure `worker.py` / `edge-assistant` service is running).")

        st.markdown("#### Recent Owner Notifications")
        for n in summary["notifications"]:
            st.caption(f"🔔 [{n['created_at']}] **{n['title']}** ({n['event_type']}): {n['message']}")


def render_task_center(settings: Settings) -> None:
    """Render the real-time Central Task Management & Self-Healing Dashboard."""
    st.subheader(":material/hub: Central Autonomous Task, Failover & Self-Healing Hub")

    # Unlimited Task Acceptance Form (accepted immediately even while rendering is running!)
    with st.expander("➕ Assign New Autonomous Parallel Task (Zero Blocking)", expanded=False):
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
            t_pub = st.checkbox("Auto-publish to YouTube after validation (Stage 25-26)", value=False)
            if st.form_submit_button("🚀 Queue Task Immediately", type="primary", width="stretch"):
                if t_instr.strip():
                    qmap = {
                        "video_production": "rendering",
                        "research": "research",
                        "ai_generation": "ai_generation",
                        "facebook_automation": "general",
                    }
                    eng = PersistentTaskEngine(settings)
                    created = eng.create_task(
                        task_type=t_type,
                        instructions=t_instr.strip(),
                        queue_name=qmap.get(t_type, "general"),
                        priority=int(t_prio),
                        config={"channel_name": t_channel.strip() or "Main Channel", "topic": t_instr.strip(), "publish_youtube": t_pub},
                    )
                    st.success(f"✅ Accepted immediately: `{created['task_id']}` (Queue: `{created['queue_name']}`, Priority: `{created['priority']}`)")
                else:
                    st.warning("Enter task instructions or a topic first.")

    # Auto-refreshing live fragment (no manual browser refresh required!)
    if hasattr(st, "fragment"):
        @st.fragment(run_every=3)
        def _live_fragment() -> None:
            _render_live_panel(settings)
        _live_fragment()
    else:
        _render_live_panel(settings)
