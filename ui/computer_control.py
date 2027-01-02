from pathlib import Path
import streamlit as st
from modules.task_engine import PersistentTaskEngine
from modules.computer_queue import setup, enqueue, ACTIONS


def render(settings):
    with st.expander("Computer Control • Mac ও Windows"):
        st.caption("স্থানীয় কম্পিউটারে companion চালিয়ে প্রতিটি অনুরোধ ১০ মিনিটের মধ্যে অনুমোদন করুন। ফাইল ও স্ক্রিনশট স্থানীয় থাকবে।")
        import io
        import zipfile
        package = io.BytesIO()
        with zipfile.ZipFile(package,"w",zipfile.ZIP_DEFLATED) as archive:
            for name in ("companion.py","requirements.txt","README.md"):
                archive.write(Path(__file__).resolve().parents[1]/"desktop"/name,name)
        st.download_button("Desktop companion",package.getvalue(),"edge-desktop.zip")
        engine = PersistentTaskEngine(settings)
        with st.form("desktop_request"):
            device = st.text_input("Device ID","my-pc")
            action = st.selectbox("অনুমোদনের জন্য কাজ",ACTIONS)
            if st.form_submit_button("অনুরোধ পাঠান"):
                try:
                    enqueue(engine,device,action)
                    st.success("কম্পিউটারে অনুমোদনের অপেক্ষায়।")
                except ValueError as exc:
                    st.error(str(exc))
        st.button("ডিভাইসের অবস্থা দেখুন")
        with engine.connect() as db:
            setup(db)
            rows = db.execute("""SELECT device,action,status,result,datetime(created,'unixepoch','localtime') AS requested
                FROM desktop_jobs ORDER BY created DESC LIMIT 30""").fetchall()
        if rows:
            st.dataframe([dict(r) for r in rows],hide_index=True)
