"""Visual Dashboard tabs for Client Bookings, Branded PDF Invoices/Quotations, Semantic RAG Knowledge, and Proactive Alerts."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from config.settings import Settings
from modules.executive_automation import ExecutiveAutomationEngine
from modules.knowledge_rag import BusinessKnowledgeRAG
from modules.proactive_engine import ProactiveEngine


def render_bookings_tab(settings: Settings) -> None:
    """Visual studio for Client Bookings (.ics calendar) & Branded PDF Invoices/Quotations."""
    engine = ExecutiveAutomationEngine(settings)

    st.subheader(":material/event_available: Client Bookings & Branded PDF Studio")
    st.caption("ক্লায়েন্ট শুট বুকিং (অটো রিমাইন্ডার + .ics ক্যালেন্ডার) এবং ব্র্যান্ডেড PDF ইনভয়েস/কোটেশন তৈরি করুন।")

    col_book, col_pdf = st.columns(2, gap="large")

    with col_book:
        with st.container(border=True):
            st.markdown("#### :material/calendar_add_on: নতুন ক্লায়েন্ট বুকিং")
            with st.form("dash_booking_form", clear_on_submit=True):
                c_name = st.text_input("ক্লায়েন্টের নাম", placeholder="যেমন: রহিম আহমেদ")
                c_phone = st.text_input("ফোন / WhatsApp", placeholder="017XXXXXXXX")
                c_service = st.text_input("সার্ভিস / শুট", placeholder="যেমন: ওয়েডিং ফটোগ্রাফি ও সিনেমাটোগ্রাফি")
                d1, d2 = st.columns(2)
                with d1:
                    ev_date = st.date_input("তারিখ", value=(datetime.now() + timedelta(days=2)).date())
                with d2:
                    ev_time = st.text_input("সময় (HH:MM)", value="16:00")
                p1, p2 = st.columns(2)
                with p1:
                    pkg_amt = st.number_input("মোট প্যাকেজ (BDT)", min_value=0.0, value=25000.0, step=500.0)
                with p2:
                    adv_amt = st.number_input("অ্যাডভান্স (BDT)", min_value=0.0, value=5000.0, step=500.0)
                c_loc = st.text_input("লোকেশন", placeholder="যেমন: ধানমন্ডি, ঢাকা")
                c_notes = st.text_input("নোট (ঐচ্ছিক)", placeholder="বিশেষ নির্দেশনা...")
                if st.form_submit_button("বুকিং কনফার্ম ও ক্যালেন্ডার তৈরি করুন", icon=":material/check_circle:", type="primary", width="stretch"):
                    if not c_name.strip() or not c_service.strip():
                        st.error("ক্লায়েন্টের নাম ও সার্ভিস লিখুন।")
                    else:
                        dt_str = f"{ev_date.isoformat()} {ev_time.strip() or '10:00'}"
                        bk = engine.book_client_appointment(
                            client_name=c_name,
                            service_type=c_service,
                            event_datetime=dt_str,
                            phone=c_phone,
                            package_amount=pkg_amt,
                            advance_paid=adv_amt,
                            location=c_loc,
                            notes=c_notes,
                        )
                        st.success(f"বুকিং #{bk['id']} সেভ হয়েছে! বাকি টাকা: ৳{bk['due_amount']:,.0f} (অটো রিমাইন্ডার সেট হয়েছে)")
                        st.rerun()

    with col_pdf:
        with st.container(border=True):
            st.markdown("#### :material/picture_as_pdf: ব্র্যান্ডেড PDF ইনভয়েস / কোটেশন")
            with st.form("dash_pdf_form", clear_on_submit=False):
                doc_type = st.selectbox("ডকুমেন্ট টাইপ", ["quotation", "invoice"], format_func=lambda x: "Quotation (কোটেশন)" if x == "quotation" else "Invoice (ইনভয়েস)")
                p_client = st.text_input("ক্লায়েন্টের নাম", placeholder="যেমন: করিম সাহেব", key="pdf_client")
                p_phone = st.text_input("ক্লায়েন্ট ফোন (ঐচ্ছিক)", placeholder="017XXXXXXXX", key="pdf_phone")
                p_items = st.text_area("সার্ভিস ও আইটেম (প্রতি লাইনে একটি)", placeholder="Bridal Portrait Session\nFull Wedding Coverage\n40-Page Luxury Album", height=96)
                m1, m2 = st.columns(2)
                with m1:
                    p_total = st.number_input("মোট টাকা (BDT)", min_value=0.0, value=35000.0, step=500.0, key="pdf_total")
                with m2:
                    p_adv = st.number_input("অ্যাডভান্স জমা (BDT)", min_value=0.0, value=10000.0, step=500.0, key="pdf_adv")
                p_notes = st.text_input("শর্তাবলী / নোট", value="50% advance to confirm booking. Delivery within 10 working days.")
                if st.form_submit_button("ব্র্যান্ডেড PDF তৈরি করুন", icon=":material/description:", type="primary", width="stretch"):
                    if not p_client.strip() or not p_items.strip():
                        st.error("ক্লায়েন্টের নাম ও সার্ভিস বিবরণ দিন।")
                    else:
                        doc = engine.generate_pdf_document(
                            doc_type=doc_type,
                            client_name=p_client,
                            items_summary=p_items,
                            total_amount_bdt=p_total,
                            advance_paid_bdt=p_adv,
                            client_phone=p_phone,
                            notes=p_notes,
                        )
                        st.session_state["last_generated_pdf"] = doc
                        st.success(f"{doc['doc_no']} তৈরি হয়েছে! বাকি টাকা: ৳{doc['due_bdt']:,.0f}")

            last_pdf = st.session_state.get("last_generated_pdf")
            if last_pdf and Path(last_pdf["pdf_path"]).exists():
                st.download_button(
                    f"ডাউনলোড করুন: {last_pdf['filename']}",
                    data=Path(last_pdf["pdf_path"]).read_bytes(),
                    file_name=last_pdf["filename"],
                    mime="application/pdf",
                    icon=":material/download:",
                    width="stretch",
                )

    st.divider()
    st.markdown("#### :material/event_note: আসন্ন ক্লায়েন্ট বুকিং তালিকা")
    bookings = engine.list_client_bookings(limit=30, status="")
    if bookings:
        df_b = pd.DataFrame(bookings)[
            ["id", "client_name", "service_type", "event_datetime", "location", "package_amount", "advance_paid", "due_amount", "status"]
        ]
        st.dataframe(df_b, hide_index=True, width="stretch")
    else:
        st.info("এখনো কোনো ক্লায়েন্ট বুকিং নেই। উপরের ফর্ম বা ভয়েস কমান্ড দিয়ে বুকিং যোগ করুন।")


def render_knowledge_tab(settings: Settings) -> None:
    """Visual studio for Semantic RAG Business Knowledge Base & Proactive Alerts."""
    rag = BusinessKnowledgeRAG(settings)
    proactive = ProactiveEngine(settings)

    st.subheader(":material/menu_book: Business Knowledge Base (RAG) & Proactive Alerts")
    st.caption("gemini-embedding-2 সিম্যান্টিক মেমোরিতে আপনার প্রাইস লিস্ট, প্যাকেজ ও নোট সেভ করুন এবং প্রো-অ্যাক্টিভ অ্যালার্ট মনিটর করুন।")

    from ui.personal_learning import panel
    panel(settings, rag)
    k_col, a_col = st.columns([1.35, 1.0], gap="large")

    with k_col:
        with st.container(border=True):
            st.markdown("#### :material/note_add: নতুন ডকুমেন্ট / প্রাইস লিস্ট ইনডেক্স করুন")
            with st.form("dash_rag_add", clear_on_submit=True):
                r_title = st.text_input("শিরোনাম", placeholder="যেমন: ২০২৭ ওয়েডিং প্যাকেজ প্রাইস লিস্ট")
                r_cat = st.selectbox("ক্যাটাগরি", ["price_list", "client_record", "photo_studio", "sop", "business"])
                r_body = st.text_area("বিস্তারিত তথ্য", placeholder="Gold Package: 35,000 BDT (Bridal + Full Shoot + Album)...", height=110)
                if st.form_submit_button("সিম্যান্টিক RAG মেমোরিতে সেভ করুন", icon=":material/auto_awesome:", type="primary", width="stretch"):
                    if not r_title.strip() or not r_body.strip():
                        st.error("শিরোনাম এবং বিস্তারিত তথ্য দিন।")
                    else:
                        with st.spinner("gemini-embedding-2 দিয়ে ইনডেক্স হচ্ছে..."):
                            doc = rag.add_document(r_title, r_body, category=r_cat, source="dashboard")
                        st.success(f"ডকুমেন্ট #{doc['id']} ({doc['chunk_count']} চাঙ্ক, {doc['embed_model'] or 'lexical'}) ইনডেক্স হয়েছে!")
                        st.rerun()

        with st.container(border=True):
            st.markdown("#### :material/search: সিম্যান্টিক সার্চ টেস্ট (বাংলা / বাংলিশ / ইংরেজি)")
            q_text = st.text_input("প্রশ্ন লিখুন", placeholder="যেমন: ওয়েডিং প্যাকেজ কত টাকা?", label_visibility="collapsed")
            if q_text.strip():
                hits = rag.search(q_text.strip(), top_k=4)
                if hits:
                    for h in hits:
                        st.markdown(f"**{h['title']}** `{h['category']}` · Score `{h['score']}`")
                        st.caption(h["snippet"])
                else:
                    st.info("কোনো মিল পাওয়া যায়নি।")

        docs = rag.list_documents(limit=30)
        if docs:
            st.markdown("#### :material/library_books: ইনডেক্স করা ডকুমেন্টসমূহ")
            for d in docs:
                c1, c2 = st.columns([5, 1], vertical_alignment="center")
                with c1:
                    st.markdown(f"**{d['title']}** `{d['category']}` · {d['chunk_count']} chunks")
                    st.caption(d.get("preview", ""))
                with c2:
                    if st.button("মুছুন", key=f"del_rag_{d['id']}", icon=":material/delete:", width="stretch"):
                        rag.delete_document(int(d["id"]))
                        st.rerun()

    with a_col:
        with st.container(border=True):
            st.markdown("#### :material/notifications_active: প্রো-অ্যাক্টিভ অ্যালার্ট সেন্টার")
            b1, b2 = st.columns(2)
            with b1:
                if st.button("এখনই স্ক্যান করুন", icon=":material/refresh:", type="primary", width="stretch"):
                    res = proactive.run_cycle(force_briefing=False)
                    st.success(f"নতুন অ্যালার্ট: {res['new_alerts']}টি")
                    st.rerun()
            with b2:
                if st.button("মর্নিং ব্রিফিং তৈরি", icon=":material/wb_sunny:", width="stretch"):
                    proactive.run_cycle(force_briefing=True)
                    st.rerun()

            alerts = proactive.list_alerts(include_acknowledged=False, limit=15)
            if not alerts:
                st.success("কোনো পেন্ডিং প্রো-অ্যাক্টিভ অ্যালার্ট নেই — সবকিছু ঠিকঠাক চলছে।")
            else:
                for a in alerts:
                    with st.container(border=True):
                        st.markdown(f"**{a['title']}**")
                        st.write(a["message"])
                        st.caption(f"{a['alert_type']} · {a['created_at']}")
                        if st.button("ঠিক আছে (Dismiss)", key=f"ack_alert_{a['id']}", icon=":material/done:", width="stretch"):
                            proactive.acknowledge_alert(int(a["id"]))
                            st.rerun()
