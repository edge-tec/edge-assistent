"""Dashboard for video-level research and opt-in view tracking."""
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

from modules.niche_research import REGIONS, LANGUAGES
from modules.youtube_research import VideoResearch, WINDOWS, ORDERS, phrases


def stamp(ts):
    return datetime.fromtimestamp(ts,timezone.utc).astimezone(ZoneInfo("Asia/Dhaka")).strftime("%d %b %Y %H:%M")


def table(rows):
    st.dataframe([{"Video":r["title"],"YouTube":r["url"],"Channel":r["channel"],
                   "Views":r["views"],"Measured VPH":r["vph"],"Avg VPH":r["avg_vph"],
                   "Views / subs":r["reach"],"Subscribers":r["subscribers"],
                   "Sample ×":r["relative"],"Acceleration ×":r["acceleration"],
                   "Seconds":r["seconds"],"Likes":r["likes"],"Comments":r["comments"],
                   "Published":stamp(r["published"]),"Checked":stamp(r["observed"]),
                   "Interval (h)":r["hours"],"Signal":"Breakout" if r["breakout"] else "Viral candidate" if r["viral"] else "",
                   **({"Tracking":r["status"]} if "status" in r else {})} for r in rows],
                 column_config={"YouTube":st.column_config.LinkColumn(display_text="Watch")},
                 hide_index=True,width="stretch")


def render_video_research(cfg):
    st.subheader("Advanced YouTube Video Research")
    st.caption("দেশ ও ভাষা সার্চকে প্রভাবিত করে। ভিউ বিশ্বব্যাপী। সব সময় ঢাকা সময় অনুযায়ী।")
    service = VideoResearch(cfg)
    tracked = service.tracked()
    watch_ids = {r["id"] for r in tracked}
    with st.expander(f"Hourly watchlist · {len(tracked)}/50"):
        st.caption("শুধু বেছে নেওয়া ভিডিওর ভিউ প্রতি ঘণ্টায় পরীক্ষা করা হয়। ওয়ার্কার ও YouTube API key প্রয়োজন। রেকর্ড ৩০ দিন থাকে।")
        if not cfg.youtube_api_key:
            st.warning("YouTube key missing. Automatic checks are paused.")
        if tracked:
            live = service.enrich(tracked)
            table(live)
            st.caption("Only views are polled. Subscriber counts, likes and comments come from the original search.")
            pick = st.selectbox("Tracked video",live,format_func=lambda r:r["title"]+" · "+r["id"])
            with service.db.connect() as db:
                samples = db.execute("SELECT stamp,views FROM yt_observations WHERE video=? ORDER BY stamp",(pick["id"],)).fetchall()
            if len(samples)>1:
                st.line_chart([{"Time":datetime.fromtimestamp(t,timezone.utc).astimezone(ZoneInfo("Asia/Dhaka")).replace(tzinfo=None),
                                "Views":v} for t,v in samples],x="Time",y="Views")
            a,b = st.columns(2)
            if a.button("Stop tracking",key="stop_"+pick["id"]):
                service.track(pick,False)
                st.rerun()
            if b.button("Reload saved observations"):
                st.rerun()
    seed = st.session_state.get("video_research_seed",{})
    market = seed.get("region",cfg.trend_region)
    with st.form("video_research"):
        topic = st.text_input("Topic or keyword",value=seed.get("topic",cfg.channel_niche),max_chars=120)
        a,b,c,d = st.columns(4)
        region = a.selectbox("Market",list(REGIONS),index=list(REGIONS).index(market) if market in REGIONS else 2,
                             format_func=REGIONS.get)
        language = b.selectbox("Language",list(LANGUAGES),index=int(seed.get("language",cfg.content_language)!="Bangla"))
        days = c.selectbox("Window",list(WINDOWS),index=list(WINDOWS).index(seed.get("days",30)),format_func=WINDOWS.get)
        order = d.selectbox("YouTube search order",list(ORDERS))
        refresh = st.checkbox("New API request · skip 30-minute cache")
        if st.form_submit_button("Research videos",type="primary"):
            try:
                with st.spinner("Checking up to 50 videos and public channel statistics…"):
                    st.session_state["yt_report_choice"] = service.search(topic,region,language,days,order,refresh)
            except ValueError as exc:
                st.error(str(exc))
                return
    history = service.history()
    if not history:
        st.info("একটি বিষয় লিখে Research videos চাপুন। নতুন সার্চে YouTube API কোটা ব্যবহার হবে।")
        return
    def label(key):
        q = history[key]["query"]
        return f"#{key} · {stamp(history[key]['created'])} · {q['region']} · {q['language']} · {WINDOWS[q['days']]} · {q['order']} · {q['topic']}"
    key = st.selectbox("Search snapshots · latest 20",list(history),format_func=label,key="yt_report_choice")
    st.session_state["current_video_sample"] = key
    report = history[key]
    if report["query"] != dict(topic=topic.strip(),region=region,language=language,days=days,order=order):
        st.info("নিচের ফলাফল সংরক্ষিত সার্চের। উপরের নতুন শর্তে দেখতে Research videos চাপুন।")
    if report["warning"]:
        st.warning(report["warning"])
    rows = service.enrich(report["rows"],report["created"])
    st.caption("Saved search at the selected time. See Hourly watchlist for subsequent observations.")
    a,b,c,d = st.columns(4)
    a.metric("Videos",len(rows))
    b.metric("Viral candidates",sum(r["viral"] for r in rows))
    c.metric("Breakouts",sum(r["breakout"] for r in rows))
    d.metric("Measured VPH",sum(r["vph"] is not None for r in rows))
    with st.expander("How to read these signals"):
        st.write("Avg VPH = total views ÷ hours since publication. Measured VPH uses the change between observations at least 30 minutes apart. A blank is missing data, not zero.")
        st.write("Viral candidate · at least 1,000 views and 3× the median average pace of at least five sampled videos in the same duration group.")
        st.write("Breakout · at least 100 measured views/hour and 2× the earlier lifetime pace, with at least one hour of earlier history.")
        st.write("≤180 seconds is a short-video proxy. Duration alone cannot confirm Shorts. Hidden subscriber counts are excluded from small-channel searches.")
    a,b = st.columns(2)
    fmt = a.selectbox("Duration",["All","Shorts candidates · ≤180s","Long · >180s"])
    signal = b.selectbox("Filter",["All videos","Viral candidates","Breakouts","Small channels","Measured VPH"])
    a,b,c = st.columns(3)
    floor = a.number_input("Minimum views",min_value=0,value=0,step=1000)
    ceiling = b.number_input("Small channel · subscribers below",min_value=1,value=10000,step=1000)
    sort = c.selectbox("Rank by",["Signals","Measured VPH","Avg VPH","Views","Views / subs","Newest"])
    selected = [r for r in rows if r["views"]>=floor
                and (fmt=="All" or (r["seconds"]<=180)==fmt.startswith("Shorts"))
                and {"All videos":True,"Viral candidates":r["viral"],"Breakouts":r["breakout"],
                     "Measured VPH":r["vph"] is not None,
                     "Small channels":r["subscribers"] is not None and r["subscribers"]<ceiling}[signal]]
    if sort!="Signals":
        field = {"Measured VPH":"vph","Avg VPH":"avg_vph","Views":"views","Views / subs":"reach","Newest":"published"}[sort]
        selected.sort(key=lambda r:r[field] if r[field] is not None else -1,reverse=True)
    if not selected:
        st.info("এই ফিল্টারে কোনো ভিডিও পাওয়া যায়নি। শর্ত পরিবর্তন করে দেখুন।")
        return
    st.caption(f"Showing {len(selected)} of {len(rows)} videos")
    table(selected)
    for col,page in zip(st.columns(3),["Low Competition Finder","Keyword Research & SEO","Competitor Analysis"]):
        if col.button(page,key="go_"+page):
            st.session_state["hub_next"] = page
            st.session_state["next_sample"] = key
            st.rerun()
    pick = st.selectbox("Video to track",selected,format_func=lambda r:r["title"]+" · "+r["id"],key=f"vid_{key}")
    a,b = st.columns(2)
    if a.button("Track views hourly" if pick["id"] not in watch_ids else "Already tracked",
                disabled=pick["id"] in watch_ids,key="watch_"+pick["id"]):
        try:
            service.track(pick,True)
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
    b.download_button("Export filtered results",json.dumps(dict(query=report["query"],videos=selected),ensure_ascii=False,indent=2),
                      file_name=f"youtube-research-{key}.json",mime="application/json")
    st.markdown("#### Repeated topics & content gaps")
    st.caption("শিরোনামে একই শব্দজোড়া কতবার এসেছে তা এই নমুনার ভেতরে গণনা করা হয়েছে। পুরো বাজারের প্রতিযোগিতা বোঝায় না।")
    counts = phrases(selected)
    if counts:
        st.dataframe([{"Phrase":pair,"Videos":n,"Sample share":f"{100*n/len(selected):.1f}%"} for pair,n in counts],
                     hide_index=True,width="stretch")
    else:
        st.caption("No repeated word pairs in these titles.")
    identity = (key,tuple(r["id"] for r in selected))
    if st.button("Find original video angles with Gemini",disabled=not cfg.gemini_api_key):
        try:
            with st.spinner("Comparing selected titles…"):
                st.session_state["yt_angles"] = (identity,service.angles(selected,report["query"]))
        except ValueError as exc:
            st.error(str(exc))
    if not cfg.gemini_api_key:
        st.caption("Add a Gemini API key for AI content-gap suggestions.")
    saved,angles = st.session_state.get("yt_angles",(None,[]))
    if saved==identity:
        st.caption("AI suggestions based on titles. Check the idea and source material before creating a video.")
        for i,angle in enumerate(angles):
            with st.container(border=True):
                st.write(angle["topic"])
                st.write("Gap · "+angle["gap"])
                st.write("Hook · "+angle["hook"])
                if st.button("Save idea for automation",key=f"yt_save_{key}_{i}"):
                    from modules.intelligence import Intelligence
                    query = report["query"]
                    item = Intelligence(cfg).save(angle["topic"][:250],query["region"],query["language"],"Viral Video Finder · "+query["topic"])
                    st.success(f"Saved idea #{item}. See Saved ideas.")
                if st.button("Open idea in Video Studio",key=f"yt_studio_{key}_{i}"):
                    st.session_state["research_topic"] = angle["topic"]
                    st.session_state["active_nav_page"] = "studio"
                    st.rerun()
