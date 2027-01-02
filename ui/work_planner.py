from datetime import datetime, timedelta, time
import streamlit as st
from modules import work_planner as planner
from modules.task_engine import PersistentTaskEngine


def render(settings):
    engine = PersistentTaskEngine(settings)
    with st.expander("দৈনিক পরিকল্পনা ও প্রকল্প • AI লেখার কাজ"):
        st.caption("পরিকল্পনা → খসড়া → যাচাই। প্রতি লক্ষ্যে তিনটি AI ধাপ। API খরচ হতে পারে। সময় সার্ভারের স্থানীয় সময়। সকাল ৮টা থেকে দৈনিক সারাংশ।")
        with st.form("new_project_plan"):
            project = st.text_input("প্রকল্পের নাম",max_chars=75)
            goal = st.text_area("কী তৈরি করতে চান?",max_chars=2000)
            date = st.date_input("শেষ তারিখ",datetime.now().date()+timedelta(days=1))
            clock = st.time_input("শেষ সময়",time(17))
            if st.form_submit_button("তিনটি ধাপ কিউতে দিন"):
                try:
                    planner.submit(engine,project,goal,datetime.combine(date,clock).timestamp())
                    st.success("পরিকল্পনা সংরক্ষিত। একই লক্ষ্য ও সময় আবার দিলে নতুন কাজ তৈরি হবে না।")
                except ValueError as exc:
                    st.error(str(exc))
        with engine.connect() as db:
            planner.init(db)
            rows = planner.listing(db)
            alerts = db.execute("""SELECT title,message,created_at FROM task_notifications
                WHERE event_type IN ('daily_briefing','deadline') ORDER BY rowid DESC LIMIT 10""").fetchall()
        for alert in alerts:
            st.text(f"{alert['created_at']} · {alert['title']}\n{alert['message']}")
        if rows:
            projects = st.multiselect("প্রকল্প বাছাই",sorted({r["project"] for r in rows}))
            visible = [r for r in rows if not projects or r["project"] in projects]
            st.dataframe([{"প্রকল্প":r["project"],"লক্ষ্য":r["goal"],"ধাপ":planner.STEPS[r["step"]][0],
                "সময়":datetime.fromtimestamp(r["deadline"]),"অগ্রাধিকার":r["priority"],
                "অবস্থা":r["status"],"ID":r["task_id"]} for r in visible],hide_index=True)
            done = [r for r in visible if r["status"]=="Completed"]
            if done:
                row = st.selectbox("ফলাফল",done,format_func=lambda r:f"{r['project']} · {planner.STEPS[r['step']][0]} · {r['task_id']}")
                import json
                st.text(json.loads(engine.get_task(row["task_id"])["assets_json"]).get("text",""))
