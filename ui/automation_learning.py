"""Task Hub controls for local reviews and opt-in writing feedback."""
import json
from datetime import datetime
import streamlit as st
from modules.automation_learning import snapshot
from modules.task_scheduler import PersistentTaskScheduler
from modules import skill_learning


def learning_option(key):
    return st.selectbox("AI লেখার কাজে শেখা উদাহরণ", ["", "long", "short", "reels"],
        format_func=lambda v: v or "বন্ধ", key=key,
        help="শুধু AI Generation কাজে প্রযোজ্য। নির্বাচিত ফরম্যাটের অনুমোদিত সংশোধন, প্রাসঙ্গিক স্কিল ও পারফরম্যান্সের সারাংশ AI সেবায় যাবে।")


def panel(settings):
    scheduler = PersistentTaskScheduler(settings)
    engine = scheduler.task_engine
    data = snapshot(engine)
    counts = data["counts"]
    st.markdown("#### Automation ও Learning")
    columns = st.columns(4)
    columns[0].metric("চালু শিডিউল", data["active_schedules"])
    columns[1].metric("ব্যক্তিগত স্মৃতি", counts["assistant_memory"])
    columns[2].metric("অনুমোদিত সংশোধন", counts["skill_edits"])
    columns[3].metric("সংরক্ষিত স্কিল সংস্করণ", counts["video_skill_versions"])
    with st.expander("দৈনিক রিপোর্ট, শেখার তথ্য ও কাজের ইতিহাস"):
        st.caption("রিপোর্ট স্থানীয়ভাবে তৈরি হয়। এটি কোনো পোস্ট, ইমেইল বা AI অনুরোধ পাঠায় না। শিডিউল চলতে কম্পিউটার ও ওয়ার্কার চালু থাকতে হবে।")
        runs = data["scheduled_24h"]
        st.write("গত ২৪ ঘণ্টায় নির্ধারিত কাজের বর্তমান অবস্থা", runs or "কোনো কাজ নেই")
        st.caption(f'জ্ঞানভান্ডারে {counts["knowledge_docs"]}টি নথি · {counts["assistant_reminders"]}টি রিমাইন্ডার · {counts["publishing_accounts"]}টি প্রকাশনা অ্যাকাউন্ট · {counts["yt_studio_projects"]}টি প্রজেক্ট · {counts["channel_publish_schedules"]}টি চ্যানেল শিডিউল')
        if data["performance"]:
            st.table([{"ফরম্যাট":fmt, **result} for fmt,result in data["performance"].items()])
        else:
            st.info("একই স্কিল সংস্করণে অন্তত ৩টি প্রকাশিত ভিডিওর ভিউ ও রিটেনশন পাওয়া গেলে তুলনা দেখাবে।")
        with engine.connect() as db:
            recent = db.execute("""SELECT assets_json FROM autonomous_tasks WHERE task_type='learning_digest'
                AND status='Completed' AND archived=0 ORDER BY rowid DESC LIMIT 7""").fetchall()
            history = db.execute("""SELECT r.triggered_at, s.name, t.status, t.task_id
                FROM schedule_runs r LEFT JOIN task_schedules s ON s.schedule_id=r.schedule_id
                JOIN autonomous_tasks t ON t.task_id=r.task_id ORDER BY r.id DESC LIMIT 15""").fetchall()
        if recent:
            reviews = [json.loads(r[0]) for r in recent]
            selected = st.selectbox("সংরক্ষিত রিপোর্ট",range(len(reviews)),
                                    format_func=lambda i:reviews[i].get("generated_at","—"))
            st.json(reviews[selected])
        if history:
            st.dataframe([dict(r) for r in history],hide_index=True)
        if st.button("এখন স্থানীয় রিপোর্ট তৈরি করুন"):
            engine.create_task("learning_digest","স্থানীয় কাজ ও শেখার সারাংশ",queue_name="general")
            st.success("রিপোর্ট কিউতে আছে। কাজ শেষ হলে নিচের রিফ্রেশ বাটন চাপুন।")
        if not any(s["task_type"]=="learning_digest" for s in scheduler.list_schedules()):
            with st.form("daily_learning_review"):
                clock = st.time_input("কম্পিউটারের স্থানীয় সময়", datetime.strptime("08:00","%H:%M").time())
                if st.form_submit_button("দৈনিক রিপোর্ট চালু করুন"):
                    scheduler.create_schedule(name="দৈনিক কাজ ও শেখার রিপোর্ট",schedule_type="daily",
                        schedule_spec=clock.strftime("%H:%M"), task_type="learning_digest",
                        instructions="স্থানীয় কাজ ও শেখার সারাংশ")
                    st.rerun()
        else:
            st.caption("রিপোর্টের শিডিউল নিয়ন্ত্রণ করতে Schedules & Calendar খুলুন।")
        if st.button("রিপোর্ট রিফ্রেশ"):
            st.rerun()
        with st.form("approved_style",clear_on_submit=True):
            fmt = st.selectbox("ফরম্যাট",["long","short","reels"])
            before = st.text_area("আগের লেখা",max_chars=2000)
            after = st.text_area("আমার সংশোধন",max_chars=2000)
            consent = st.checkbox("লেখার উদাহরণ হিসেবে সেভ ও AI কাজে ব্যবহারের অনুমতি দিচ্ছি")
            if st.form_submit_button("সংশোধন সংরক্ষণ"):
                if not before.strip() or not after.strip() or before.strip()==after.strip() or not consent:
                    st.error("আলাদা দুটি লেখা দিয়ে অনুমতি দিন।")
                else:
                    skill_learning.remember(settings.db_path,fmt,[("narration",before.strip(),after.strip())],consent=True)
                    st.rerun()
        for item,fmt,field,before,after in skill_learning.corrections(settings.db_path)[:10]:
            st.text(f"{fmt} · {field}\n{before} → {after}")
            if st.button("উদাহরণ ভুলে যান",key=f"forget_example_{item}"):
                skill_learning.forget(settings.db_path,item)
                st.rerun()
