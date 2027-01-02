"""Show verified service access without rendering provider responses."""
import streamlit as st
from modules.integration_status import integration_status, SERVICES, DETAIL

LABELS = {key: item[0] for key,item in SERVICES.items()}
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
MEANINGS = DETAIL


def render_health(settings):
    with st.expander("API ও Integration Status", expanded=True):
        st.caption("সেভ করা সেটিংস পরীক্ষা করুন। সক্রিয় AI মডেলগুলোর ছোট অনুরোধে কোটা বা খরচ লাগতে পারে। বাংলা অডিও ও SMTP লগইনও যাচাই হবে। কোনো পোস্ট বা মেসেজ পাঠানো হবে না।")
        live = st.button("⚡ One-Click Test All APIs", type="primary", icon=":material/network_check:", key="integration_check")
        with st.spinner("সংযোগ যাচাই হচ্ছে…"):
            report = integration_status(settings, live=live)
        states = report["states"]
        names = report.get("names") or {}
        previous = report.get("previous")
        if previous:
            from datetime import datetime
            st.caption(f'আগের পরীক্ষা {datetime.fromtimestamp(previous["checked_at"]):%Y-%m-%d %H:%M:%S} · বর্তমান সংযোগ আবার যাচাই করুন।')
        st.table(
            [
                {
                    **({"আগের ফল": previous["states"][k]} if previous else {}),
                    "Service": f"{label} ({names[k]})" if names.get(k) else label,
                    "স্ট্যাটাস": STATUS.get(states[k], "🟡 Unverified"),
                    "অর্থ": MEANINGS.get(states[k], "সেটিংস আছে, যাচাই হয়নি"),
                }
                for k, label in LABELS.items()
            ]
        )
        st.caption("ফল ৬০ সেকেন্ড ক্যাশ রাখা হয়। চ্যানেল বা অ্যাকাউন্ট দেখা গেলেও প্রকাশের অনুমতি আলাদা।")
        if report["gemini_retry_seconds"]:
            st.warning(f'Gemini-তে আবার অনুরোধের আগে অন্তত {report["gemini_retry_seconds"]} সেকেন্ড অপেক্ষা করুন।')
