"""Owner-reviewed learning for the single-admin dashboard."""
import hashlib
import json
import streamlit as st
from modules.assistant_state import AssistantState
from modules.memory_store import AssistantMemoryStore
from modules.document_import import extract


def panel(settings, rag):
    store = AssistantMemoryStore(settings.db_path)
    state = AssistantState(settings.db_path)
    with st.expander("ব্যক্তিগত মেমোরি, পছন্দ ও সংশোধন"):
        st.caption("সংরক্ষিত তথ্য প্রাসঙ্গিক উত্তরের জন্য AI সেবায় যেতে পারে। পাসওয়ার্ড বা PIN লিখবেন না।")
        category = st.selectbox("তথ্যের ধরন", ["personal", "preference", "correction"])
        key = st.text_input("বিষয়", max_chars=100)
        value = st.text_area("মনে রাখার তথ্য", max_chars=600)
        if st.button("তথ্য সংরক্ষণ"):
            try:
                store.remember(category, key, value)
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
        query = st.text_input("মেমোরি খুঁজুন")
        facts = store.search(query, 100) if query.strip() else store.list_facts(100)
        if facts:
            fact = st.selectbox("সংরক্ষিত তথ্য", facts, format_func=lambda f: f"{f['category']} · {f['fact_key']}")
            edited = st.text_area("সঠিক তথ্য", fact["fact_value"], key=f"edit_fact_{fact['id']}")
            if st.button("সংশোধন মনে রাখুন", disabled=not edited.strip()):
                store.remember(fact["category"], fact["fact_key"], edited)
                st.rerun()
            if st.checkbox("নির্বাচিত তথ্য মুছতে চাই", key=f"del_fact_{fact['id']}") and st.button("তথ্য মুছুন"):
                store.delete_fact(fact["id"])
                st.rerun()
    with st.expander("আগের কথোপকথন খুঁজুন ও সংশোধন করুন"):
        st.caption("ইতিহাস সংরক্ষণ " + ("চালু" if state.preferences()["remember"] else "বন্ধ"))
        turns = state.search_lifetime_history(st.text_input("কথোপকথনের শব্দ"), 50)
        if turns:
            turn = st.selectbox("কথোপকথন", turns, format_func=lambda t: f"{t['time']} · {t['user'][:65]} · #{t['id']}")
            st.text(turn["user"])
            answer = st.text_area("উত্তর", turn["assistant"], key=f"turn_edit_{turn['id']}", max_chars=2400)
            if st.button("ইতিহাসে উত্তর সংশোধন", disabled=not answer.strip()):
                state.revise_turn(turn["id"], answer)
                st.rerun()
            if st.checkbox("এই কথোপকথন মুছতে চাই", key=f"del_turn_{turn['id']}") and st.button("কথোপকথন মুছুন"):
                state.revise_turn(turn["id"], None)
                st.rerun()
    with st.expander("সফল ও ব্যর্থ AI কাজ থেকে শিক্ষা"):
        with store.connect() as db:
            tasks = db.execute("""SELECT task_id,instructions,status,config_json FROM autonomous_tasks
                WHERE archived=0 AND task_type='ai_generation' AND lower(status) IN ('completed','failed')
                ORDER BY rowid DESC LIMIT 100""").fetchall() if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='autonomous_tasks'").fetchone() else []
        if tasks:
            task = st.selectbox("কাজ", [dict(t) for t in tasks], format_func=lambda t: f"{t['status']} · {t['instructions'][:80]} · {t['task_id'][:8]}")
            group = "success" if task["status"].lower()=="completed" else "failure"
            formats = ["short","long","reels"]
            default = json.loads(task["config_json"] or "{}").get("learning_profile")
            fmt = st.selectbox("পরবর্তী কাজের ফরম্যাট", formats, index=formats.index(default) if default in formats else 0)
            note = st.text_area("যা আবার করতে হবে" if group=="success" else "যা এড়িয়ে চলতে হবে", max_chars=300, key="lesson_"+task["task_id"])
            if st.button("এই ফরম্যাটের জন্য শিক্ষা রাখুন", disabled=not note.strip()):
                store.remember(group+"_"+fmt, fmt+" "+task["task_id"], note)
                st.rerun()
        else:
            st.caption("AI Generation কাজ শেষ হলে এখানে দেখা যাবে।")
    with st.expander("PDF, Word ও টেক্সট থেকে তথ্য যোগ করুন"):
        upload = st.file_uploader("৮ MB পর্যন্ত", type=["pdf","docx","txt","md"])
        if upload:
            data = upload.getvalue()
            try:
                content = extract(upload.name, data)
            except ValueError as exc:
                st.error(str(exc))
                return
            digest = hashlib.sha256(data).hexdigest()
            body = st.text_area("লেখা যাচাই করুন", content, key="doc_"+digest, max_chars=60000)
            st.caption("স্থানীয়ভাবে সূচি তৈরি হবে। প্রশ্নের সঙ্গে মেলা অংশ AI সেবায় যেতে পারে।")
            if st.button("Knowledge Base-এ রাখুন", disabled=not body.strip()):
                rag.add_document(upload.name, body, source="upload", embed=False)
                st.success("সংরক্ষিত হয়েছে।")
