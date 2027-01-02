"""Live operational status and job controls for the master dashboard."""
import os
import time
from datetime import datetime
import requests
import streamlit as st

from modules import access
from modules.operations import Ops


def signed_in():
    if access.local_request(st.context.ip_address, st.context.headers):
        return
    if not access.allowed(st.session_state.get("_admin")):
        st.rerun()


@st.fragment(run_every=10)
def monitor(ops):
    signed_in()
    try:
        health = ops.health()
    except Exception:
        st.error("Database health check failed")
        return
    try:
        port = int(os.getenv("API_PORT","8008"))
        r = requests.get(f"http://127.0.0.1:{port}/health",timeout=1,allow_redirects=False)
        api = r.status_code == 200 and r.json().get("service") == "edge-growth-unified-api"
    except (ValueError,requests.RequestException):
        api = False
    cols = st.columns(5)
    for col,label,value in zip(cols,["API","Worker","Database","FFmpeg","Free disk"],
            ["Online" if api else "Offline","Online" if health["worker"] else "Offline",
             "OK","Found" if health["ffmpeg"] else "Missing",f"{health['disk_free_gb']} GB"]):
        col.metric(label,value)
    st.caption("Updated every 10 seconds · Server time " + datetime.now().strftime("%H:%M:%S"))
    if not health["worker"]:
        st.warning("Worker offline. Jobs and daily backups resume when worker.py starts.")
    if health["disk_free_gb"] < 2:
        st.warning("Low disk space. Check available space before rendering.")
    if health["backup_error"]:
        st.error("Backup failed · "+health["backup_error"])
    stamp = health["last_backup"]
    if not stamp or time.time()-stamp > 90000:
        st.warning("No verified backup in the last 25 hours.")
    else:
        st.caption("Latest verified backup · "+datetime.fromtimestamp(stamp).isoformat(timespec="seconds"))
    if health["queue"].get("review"):
        st.warning("Check held videos in Video Calendar and verify the destination before resubmitting.")
    with ops.db() as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fb_reply_claims'").fetchone():
            held = conn.execute("""SELECT external_id,updated FROM fb_reply_claims
                WHERE phase='review' OR (phase='dispatching' AND updated<?)
                ORDER BY updated DESC LIMIT 50""", (int(time.time())-120,)).fetchall()
            if held:
                st.warning("Facebook রিপ্লাই পৌঁছেছে কি না নিশ্চিত হওয়া যায়নি। আবার পাঠানোর আগে পেজে যাচাই করুন।")
                with st.expander("Facebook delivery review · latest 50"):
                    st.dataframe([{"Event ID": row[0], "Server time": datetime.fromtimestamp(row[1]).isoformat()}
                                  for row in held], hide_index=True, width="stretch")
    from modules.proactive_engine import ProactiveEngine
    engine = ProactiveEngine(ops.cfg)
    alerts = engine.list_alerts(limit=30)
    with st.expander(f"Active alerts · {len(alerts)} shown", expanded=bool(alerts)):
        st.caption("Automatic checks every minute · Telegram requires HEALTH_TELEGRAM=true, live mode and Telegram credentials.")
        for item in alerts:
            st.text(f"{item['created_at']} · {item['title']} — {item['message']}")
            if st.button("Acknowledge", key=f"ops_ack_{item['id']}"):
                engine.acknowledge_alert(item["id"])
                st.rerun()
    st.write("Queue",health["queue"])
    rows = ops.jobs()
    if rows:
        st.dataframe([{k:r[k] for k in ("id","kind","topic","status","stage","project","tries","error","dry")} for r in rows],
                     hide_index=True,width="stretch")
    st.markdown("#### Gemini usage")
    days = st.selectbox("Period in days",[1,7,30],index=2)
    usage = ops.usage(days)
    if usage:
        a,b,c = st.columns(3)
        a.metric("SDK calls",sum(r["calls"] for r in usage))
        unpriced = sum(r["unpriced"] for r in usage)
        b.metric("Priced calls · estimated USD",f'{sum(r["estimated_usd"] or 0 for r in usage):.6f}' if unpriced < sum(r["calls"] for r in usage) else "—")
        c.metric("Unpriced calls",unpriced)
        st.dataframe(usage,hide_index=True,width="stretch")
        reasons = ops.outcomes(days)
        if reasons:
            st.caption("ব্যর্থ ও বাতিল অনুরোধ। legacy_unknown মানে পুরোনো রেকর্ডে কারণ সংরক্ষিত নেই।")
            for row in reasons:
                row["last_seen"] = datetime.fromtimestamp(row["last_seen"]).isoformat(timespec="seconds")
            st.dataframe(reasons,hide_index=True,width="stretch")
    else:
        st.caption("No Gemini calls recorded in this period.")


def render_operations(settings):
    ops = Ops(settings)
    st.subheader("System health & jobs")
    monitor(ops)
    if st.button("Refresh job controls"):
        st.rerun()
    left,right = st.columns(2)
    with left:
        st.markdown("#### Background work")
        with st.form("ops_enqueue"):
            kind = st.selectbox("Task",["script","video","report","backup"])
            topic = st.text_input("Topic for scripts and videos")
            fmt = st.radio("Format",["short","long"],horizontal=True)
            st.caption("Video jobs publish in live mode. Reports are generated locally.")
            if st.form_submit_button("Queue task"):
                try:
                    job_id = ops.enqueue(kind,topic,fmt)
                    st.success(f"Queued job #{job_id}")
                except ValueError as exc:
                    st.error(str(exc))
        rows = ops.jobs(200)
        if rows:
            job = st.selectbox("Inspect job",rows,format_func=lambda j:f"#{j['id']} · {j['kind']} · {j['status']}")
            if job["kind"] == "studio" and job["status"] == "review":
                st.warning("Check the connected YouTube channel for this upload before resolving.")
                decision = st.selectbox("Upload verification", ["Pending","Confirmed uploaded","Confirmed absent"])
                if st.button("Resolve without uploading", disabled=decision=="Pending"):
                    ops.resolve_studio_review(job["id"], decision=="Confirmed uploaded")
                    st.rerun()
            if job["status"] == "retry":
                st.caption("Next retry · " + datetime.fromtimestamp(job["due"]).isoformat(timespec="seconds"))
            if job["result"]:
                st.code(job["result"],language=None)
            if job["status"] in ("queued","retry","failed") and job["kind"] not in ("publish","activity"):
                action = "retry" if job["status"]=="failed" else "cancel"
                if st.button(action.title()+" selected job"):
                    ops.action(job["id"],action)
                    st.rerun()
    with right:
        st.markdown("#### Model pricing")
        st.caption("USD per million tokens. New rates apply to future calls. Missing usage or prices stay unpriced. Estimates exclude provider discounts and non-token charges.")
        with ops.db() as db:
            prices = [dict(row) for row in db.execute("SELECT * FROM ops_prices")]
        if prices:
            st.dataframe(prices,hide_index=True)
        with st.form("model_prices"):
            model = st.text_input("Exact model ID",value=settings.gemini_model)
            incoming = st.number_input("Input USD",min_value=0.0,format="%.6f",value=None)
            outgoing = st.number_input("Output USD",min_value=0.0,format="%.6f",value=None)
            if st.form_submit_button("Save rates"):
                if incoming is None or outgoing is None or not model.strip():
                    st.error("Enter both rates and a model ID.")
                else:
                    ops.set_price(model,incoming,outgoing)
                    st.rerun()
        st.markdown("#### Database backups")
        st.caption("Daily SQLite snapshot · newest seven retained · includes app data, jobs and usage. Admin credentials are separate.")
        st.code(str(ops.folder),language=None)
        from modules.snapshots import verified
        for path in ops.snapshots():
            if not verified(path):
                st.error(f"{path.name} · Verification failed. Do not restore.")
                continue
            st.text(f"{path.name} · {path.stat().st_size/1024:.0f} KB")
