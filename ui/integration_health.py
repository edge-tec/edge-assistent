"""Show verified service access without rendering provider responses."""
import streamlit as st
from modules.integration_status import integration_status

LABELS = {
    "gemini_ai":"Gemini · text generation", "youtube_data":"YouTube Data · channel",
    "youtube_oauth":"YouTube OAuth · channel", "pixabay":"Pixabay · video search",
    "pexels":"Pexels · video list", "facebook_page":"Facebook · page",
    "instagram":"Instagram · account", "telegram":"Telegram · chat",
    "whatsapp":"WhatsApp · phone", "smtp_email":"SMTP · configuration only",
}
STATUS = {
    "connected": "🟢 Connected",
    "unverified": "🟡 Unverified",
    "rate_limited": "🟠 Rate Limited",
    "access_denied": "🔴 Access Denied",
    "missing": "⚪ Missing",
    # Legacy fallbacks normalized cleanly to the 5-tier taxonomy
    "timeout": "🟡 Unverified",
    "network_error": "🟡 Unverified",
    "invalid_response": "🟡 Unverified",
    "needs_oauth": "🔴 Access Denied",
}
MEANINGS = {
    "connected": "লাইভ যাচাই সফল",
    "unverified": "সেটিংস আছে, যাচাই হয়নি",
    "rate_limited": "অনুরোধের সীমা পূর্ণ",
    "access_denied": "অনুমতি পাওয়া যায়নি",
    "missing": "কনফিগারেশন অসম্পূর্ণ",
    "timeout": "নেটওয়ার্ক যাচাই অসম্পূর্ণ",
    "network_error": "নেটওয়ার্ক যাচাই অসম্পূর্ণ",
    "invalid_response": "যাচাই অসম্পূর্ণ",
    "needs_oauth": "অনুমতি পাওয়া যায়নি (পুনরায় সাইন ইন করুন)",
}


def render_health(settings):
    with st.expander("API ও Integration Status", expanded=True):
        st.caption("সেভ করা সেটিংস পরীক্ষা করুন। Gemini-তে ছোট একটি টেক্সট অনুরোধ ও অন্য সেবায় তথ্য পড়ার অনুরোধ যাবে। কোনো পোস্ট বা মেসেজ পাঠানো হবে না।")
        live = st.button("⚡ One-Click Test All APIs", type="primary", icon=":material/network_check:", key="integration_check")
        with st.spinner("সংযোগ যাচাই হচ্ছে…"):
            report = integration_status(settings, live=live)
        states = report["states"]
        st.table(
            [
                {
                    "Service": label,
                    "স্ট্যাটাস": STATUS.get(states[k], "🟡 Unverified"),
                    "অর্থ": MEANINGS.get(states[k], "সেটিংস আছে, যাচাই হয়নি"),
                }
                for k, label in LABELS.items()
            ]
        )
        st.caption("ফল ৬০ সেকেন্ড ক্যাশ রাখা হয়। চ্যানেল বা অ্যাকাউন্ট দেখা গেলেও প্রকাশের অনুমতি আলাদা।")
        if report["gemini_retry_seconds"]:
            st.warning(f'Gemini-তে আবার অনুরোধের আগে অন্তত {report["gemini_retry_seconds"]} সেকেন্ড অপেক্ষা করুন।')
