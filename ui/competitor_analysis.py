"""Detailed diagnostics for one channel in a saved comparison."""
import json
from datetime import datetime
from statistics import median
from zoneinfo import ZoneInfo

import streamlit as st

from modules.competitor_analysis import Growth, benchmark, describe, opportunities, thumbnail_patterns
from ui.youtube_research import stamp


def length(seconds):
    seconds = round(seconds)
    return f"{seconds//60}:{seconds%60:02d}"


def growth_panel(service,cid,name):
    growth = Growth(service.cfg)
    active = growth.monitors().get(cid)
    with st.expander("Channel growth · public totals",expanded=True):
        days = st.selectbox("Growth history (days)",[7,15,30,90,180],index=2)
        series = growth.series(cid,days)
        a,b = st.columns(2)
        for col,field in [(a,"subscribers"),(b,"views")]:
            measured = [r for r in series if r[field] is not None]
            last = series[-1][field] if series else None
            delta = None
            if last is not None and len(measured)>1:
                diff = last-measured[0][field]
                delta = f"{diff:+,}"
                if measured[0][field]:
                    delta += f" ({diff/ measured[0][field]:+.1%})"
            col.metric("Subscribers" if field=="subscribers" else "Channel views",f"{last:,}" if last is not None else "—",delta)
            if len(measured)>1:
                col.line_chart([{"Time":datetime.fromtimestamp(r["stamp"],ZoneInfo("Asia/Dhaka")).replace(tzinfo=None),
                                 field:r[field]} for r in measured],x="Time",y=field)
        if series:
            st.caption(f"Observed {stamp(series[0]['stamp'])} – {stamp(series[-1]['stamp'])} · Dhaka. Public subscriber counts may be hidden or rounded.")
        if len(series)<2:
            st.info("গ্রোথ দেখতে অন্তত দুটি স্ক্যান প্রয়োজন। আবার স্ক্যান করুন অথবা দৈনিক ট্র্যাকিং চালু করুন।")
        if active:
            st.caption(f"Daily tracking · {active['status']} · Next check after {stamp(active['due'])} Dhaka")
        if st.button("Stop daily tracking" if active else "Track this channel daily",key="growth_"+cid):
            try:
                growth.track(cid,name,not active)
                st.rerun()
            except ValueError as exc:
                st.warning(str(exc))
        st.caption("Daily checks require the worker and YouTube API quota. History is kept for up to 180 days.")


def monitor_list(cfg):
    growth = Growth(cfg)
    monitors = growth.monitors()
    if not monitors:
        return
    with st.expander(f"Daily channel monitors · {len(monitors)}/50"):
        cid = st.selectbox("Tracked channel",list(monitors),format_func=lambda c:monitors[c]["name"]+" · "+c)
        series = growth.series(cid,180)
        if series:
            st.dataframe([{"Checked (Dhaka)":stamp(r["stamp"]),"Subscribers":r["subscribers"],"Views":r["views"]}
                          for r in reversed(series)],hide_index=True,width="stretch")
        if st.button("Remove monitor",key="stop_monitor_"+cid):
            growth.track(cid,monitors[cid]["name"],False)
            st.rerun()


def channel_detail(service,key,report,rows,channel,subset,q):
    cid = channel["channel_id"]
    signal = report.get("signals",{}).get(cid)
    zone = st.selectbox("Upload time zone",["Asia/Dhaka","UTC","Asia/Kolkata","America/New_York","Europe/London","Europe/Athens"])
    summary = describe(subset,zone)
    top = summary["top"]
    first = top[0]
    st.markdown("#### Top uploads by views")
    a,b,c = st.columns(3)
    a.metric("Top views",f"{first['views']:,}")
    b.metric(f"Top {len(top)} · median duration",length(summary["median_top_seconds"]))
    c.metric("All · median duration",length(summary["median_seconds"]))
    st.dataframe([{"Title":r["title"],"Watch":r["url"],"Views":r["views"],"Avg views/hour":r["avg_vph"],
                   "Duration":length(r["seconds"]),"Published":datetime.fromtimestamp(r["published"],ZoneInfo(zone)).strftime("%a %Y-%m-%d %H:%M")}
                  for r in top],hide_index=True,width="stretch",column_config={"Watch":st.column_config.LinkColumn(display_text="Watch")})
    st.write("Fastest average views/hour · "+summary["fastest"]["title"])
    with st.expander("Upload timing, frequency and titles",expanded=True):
        a,b,c = st.columns(3)
        a.metric("Sampled uploads/week",f"{7*len(subset)/report['days']:.1f}")
        b.metric("Median days apart",summary["median_gap"] if summary["median_gap"] is not None else "—")
        c.metric("Median title characters · top videos",summary["title_chars"])
        st.caption("Latest 30 uploads at most. Older uploads within the window may be missing. Publication hours do not establish the best time to post.")
        peak = summary["hours"][0]["uploads"]
        if peak>1:
            common = ", ".join(h["hour"] for h in summary["hours"] if h["uploads"]==peak)
            st.write(f"Most frequent publication hour · {common} ({zone}) · {peak} uploads per matching hour")
        else:
            st.caption("No repeated upload hour in this sample.")
        a,b = st.columns(2)
        a.dataframe(summary["slots"],hide_index=True,width="stretch")
        b.dataframe([{"Title pattern":p,"Top videos":n} for p,n in summary["title_patterns"].items()],hide_index=True,width="stretch")
        if summary["phrases"]:
            st.write("Repeated phrases · "+" · ".join(summary["phrases"]))
    growth_panel(service,cid,channel["channel"])
    st.markdown("#### Thumbnail & audience patterns")
    if signal is None:
        st.caption("Run a new scan with thumbnail and comment analysis enabled.")
    else:
        thumbs = signal["thumbnails"]
        if thumbs:
            patterns = thumbnail_patterns(thumbs)
            if patterns:
                st.write(" · ".join(f"{label} ({n}/{len(thumbs)})" for label,n in patterns.items()))
                st.caption("Visual heuristics · high contrast ≥55 luminance deviation, strong saturation ≥50%, dark <100 and bright ≥155 on a 0–255 scale. These signals do not measure clicks.")
            columns = st.columns(len(thumbs))
            for col,(vid,t) in zip(columns,thumbs.items()):
                col.image(t["url"],width="stretch")
                col.caption(f"Dominant {t['color']} · Contrast {t['contrast']} · Saturation {t['saturation']}%")
                col.link_button("Source video","https://www.youtube.com/watch?v="+vid)
            st.caption(f"Median brightness {median(t['brightness'] for t in thumbs.values()):g}/255 · median contrast {median(t['contrast'] for t in thumbs.values()):g} (luminance standard deviation). Thumbnail previews are live. Measurements reflect scan time.")
        else:
            st.caption("Thumbnail measurements unavailable.")
        st.caption(f"Top {signal['checked']} videos by views · up to 50 relevant top-level comments each. Questions and requests are estimated from wording.")
        a,b = st.columns(2)
        a.metric("Distinct comments",signal["comments"])
        b.metric("Possible requests",signal["requests"])
        if signal["unavailable"]:
            st.warning(f"Comments unavailable on {len(signal['unavailable'])} videos. These videos are excluded from the counts.")
        for col,label,field in [(a,"Repeated phrases","topics"),(b,"Repeated requests","requested")]:
            col.write(label)
            if signal[field]:
                col.dataframe(signal[field],hide_index=True,width="stretch")
            else:
                col.caption("No repeated phrases found.")
    own = [r for r in rows if r["channel_id"]==report.get("own_id")]
    gaps = benchmark(own,subset)
    st.markdown("#### Your channel vs competitor")
    if not own:
        st.info("নিজের চ্যানেলের URL বা @handle দিয়ে একই সময়ে দুই চ্যানেল স্ক্যান করুন।")
    elif not gaps:
        st.info("একই দৈর্ঘ্যের গ্রুপে দুই চ্যানেলেরই অন্তত তিনটি করে ভিডিও প্রয়োজন।")
    else:
        st.write(own[0]["channel"]+" vs "+channel["channel"])
        st.dataframe(gaps,hide_index=True,width="stretch")
        st.caption("Medians within each duration group. Engagement = public likes and comments ÷ views. A longer upload interval flags lower frequency, not necessarily lower quality.")
        tips = {"Views/hour":"প্রথম কয়েক সেকেন্ডে মূল ফলাফল দেখিয়ে নতুন হুক পরীক্ষা করুন।",
                "Engagement %":"ভিডিওর শেষে দর্শকের কাছে নির্দিষ্ট প্রশ্ন রাখুন।",
                "Days between uploads":"ভিডিও প্রকাশের ব্যবধান বেশি। ধারাবাহিক প্রকাশের জন্য ক্যালেন্ডার ব্যবহার করুন।"}
        for gap in gaps:
            if gap["gap"]:
                st.write(f"{gap['format']} · {gap['metric']} · "+tips[gap["metric"]])
    st.markdown("#### Original video opportunities")
    prompts = [r["phrase"] for r in (signal or {}).get("requested",[])] or summary["phrases"]
    suggestions = [("যেভাবে কাজ করে ও সাধারণ ভুলগুলো — " if q["language"]=="Bangla" else "How it works and common mistakes — ")+p
                   for p in prompts[:3]]
    if not suggestions:
        suggestions = [q["topic"]]
    if st.button("Generate ideas from this analysis",key=f"angles_{key}_{cid}",disabled=not service.cfg.gemini_api_key):
        try:
            st.session_state["competitor_angles"] = (key,cid,opportunities(service.cfg,summary,signal or {},gaps))
        except ValueError as exc:
            st.error(str(exc))
    saved,channel_id,ideas = st.session_state.get("competitor_angles",(None,None,[]))
    if (saved,channel_id)==(key,cid):
        st.dataframe(ideas,hide_index=True,width="stretch")
        suggestions = [i["topic"] for i in ideas]+suggestions
    chosen = st.selectbox("Idea to edit",suggestions,key=f"opportunity_{key}_{cid}_{len(suggestions)}")
    st.download_button("Export channel analysis",json.dumps(dict(created=report["created"],channel=channel,
        zone=zone,patterns=summary,audience=signal,comparison=gaps,ideas=suggestions,
        thumbnail_patterns=thumbnail_patterns((signal or {}).get("thumbnails",{})),
        growth=Growth(service.cfg).series(cid,180)),ensure_ascii=False,indent=2),file_name="competitor-analysis.json",mime="application/json")
    return chosen
