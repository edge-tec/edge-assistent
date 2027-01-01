"""Authenticated research workspace. Only the explicit apply action changes settings."""
import json
import streamlit as st

from modules.niche_research import RESEARCH_DAYS, LANGUAGES, REGIONS, WEIGHTS, FILTERS, Research, clean_name, shortlist


def score_label(row):
    return f"{row['score']:g}/{row['maximum']}" if row["maximum"] else "—"


def render_research(cfg,save):
    st.subheader("AI Niche Research & Selection")
    st.caption("বর্তমান নিশ · "+cfg.channel_niche+"  ·  "+cfg.trend_region+"  ·  "+cfg.content_language)
    service = Research(cfg)
    selected = research_form(cfg,service)
    if selected:
        st.session_state["niche_report_id"] = selected
    reports = dict(service.history())
    if not reports:
        st.info("Compare niches দিয়ে নিজের তালিকা যাচাই করুন। Discover দিয়ে একটি বিষয় থেকে আরও নির্দিষ্ট নিশ খুঁজুন।")
        return
    def label(key):
        r = reports[key]
        q = r["query"]
        return f"#{key} · {r['created'][:16]} UTC · {q['region']} · {q['language']} · {q['days']} days · {q['names'][0]}"
    if st.session_state.get("niche_report_id") not in reports:
        st.session_state.pop("niche_report_id",None)
    key = st.selectbox("Saved research · latest 20",list(reports),format_func=label,key="niche_report_id")
    report = reports[key]
    if st.button("Open AI Niche Scoring System"):
        st.session_state["scoring_next"] = key
        st.session_state["hub_next"] = "AI Niche Scoring System"
        st.rerun()
    st.caption("Niche Finder uses Balanced weights. Explore other profiles in AI Niche Scoring System.")
    q = report["query"]
    for note in report["notes"]:
        st.warning(note)
    st.markdown("#### Niche comparison")
    filters = st.multiselect("Shortlist · match all selected criteria",list(FILTERS),key=f"filters_{key}",
        help="Small-channel opportunity requires at least half of known channels below 10K subscribers. Evergreen and faceless require 7/10, revenue 10/15, faster uploads 7.6/15 momentum. Missing values do not qualify.")
    results = shortlist(report["results"],filters)
    st.download_button("Download full report",json.dumps(report,ensure_ascii=False,indent=2),
                       file_name=f"niche-report-{key}.json",mime="application/json")
    if not results:
        st.info("এই শর্তগুলোতে পর্যাপ্ত তথ্যসহ কোনো নিশ মেলেনি। ফিল্টার কমিয়ে দেখুন।")
        return
    st.caption("ভিউ বিশ্বব্যাপী মোট ভিউ থেকে হিসাব করা। দেশ ও ভাষা সার্চের ফিল্টার। এটি নির্দিষ্ট দেশের দর্শকসংখ্যা বা সার্চ ভলিউম নয়।")
    st.dataframe([{"Niche":r["name"],"Score":score_label(r),"Videos":len(r["rows"]),
                   "Median views/day":r["median_daily"],"Channels <10K":f"{r['small']}/{r['known']}" if r["known"] else "—",
                   "Recent / older":round(r["ratio"],2) if r["ratio"] is not None else None,
                   "AI evergreen /10":r["points"].get("evergreen"),"AI faceless /10":r["points"].get("faceless")}
                  for r in results],hide_index=True,width="stretch")
    if any(r["maximum"]<100 for r in results):
        st.info("অসম্পূর্ণ স্কোরের পাশে উপলব্ধ পয়েন্টের সীমা দেখানো হয়েছে। ভিন্ন মাপকাঠির স্কোর সরাসরি তুলনা করবেন না।")
    with st.expander("How scores work"):
        st.write("Demand · 25 — 5 × log₁₀(1 + median views/day), capped at 25. Minimum five videos. First-day views use a full day.")
        st.write("Opportunity · 20 — share of visible channels below 10,000 subscribers × 20. Minimum five known channels. This suggests room for smaller creators, not a direct measure of competition.")
        st.write("Momentum · 15 — compare median daily views of uploads in the newer and older halves of the window. Three videos per half required. Points = 15 × ratio / (1 + ratio). This compares groups, not growth of the same videos.")
        st.write("AI estimates · revenue options 15, evergreen 10, faceless production 10, ease of licensing 5. No earnings or rights guarantee. Results are grouped by available points, then score.")
    names = [r["name"] for r in results]
    selected = st.selectbox("Explore a niche",names,key=f"niche_choice_{key}")
    row = results[names.index(selected)]
    left,mid,right = st.columns(3)
    left.metric("Opportunity score",score_label(row))
    mid.metric("YouTube sample",len(row["rows"]))
    right.metric("Median views/day",f"{row['median_daily']:,.1f}" if row["rows"] else "—")
    st.caption("  ·  ".join(f"{k.title()} {row['points'][k]:g}/{cap}" for k,cap in WEIGHTS.items() if k in row["points"]))
    idea = row["idea"]
    choices = [selected]
    if idea:
        st.markdown("#### AI assessment")
        st.write(idea["rationale"])
        st.write("Risk · "+idea["risk"])
        st.write("Micro-niche · "+idea["micro_niche"])
        st.write("First video · "+idea["first_video"])
        try:
            micro = clean_name(idea["micro_niche"])
            if micro!=selected:
                choices.append(micro)
        except ValueError:
            pass
    if row["rows"]:
        with st.expander("Source videos · sorted by views per day"):
            st.dataframe([{k:v for k,v in item.items() if k not in ("channel_id","age")} for item in row["rows"]],
                column_config={"url":st.column_config.LinkColumn("YouTube",display_text="Watch")},hide_index=True,width="stretch")
    else:
        st.warning("এই নিশের জন্য কোনো YouTube নমুনা পাওয়া যায়নি।")
    with st.container(border=True):
        target = st.radio("Channel niche",choices,key=f"target_{key}_{selected}")
        if target!=selected:
            st.caption("এই মাইক্রো-নিশটি AI প্রস্তাব করেছে। এর জন্য আলাদা YouTube বিশ্লেষণ করা হয়নি।")
        st.caption(f"Apply করলে Channel Niche, Trend Region ({q['region']}) এবং Content Language ({q['language']}) বদলাবে। কোনো ভিডিও প্রকাশ হবে না।")
        if st.button("Apply to channel",key=f"apply_{key}_{selected}",type="primary"):
            save({"CHANNEL_NICHE":clean_name(target),"TREND_REGION":q["region"],"CONTENT_LANGUAGE":q["language"]})
            st.rerun()
        if st.button("Research videos for this niche"):
            st.session_state["video_research_seed"] = {**q, "topic":target}
            st.session_state["hub_next"] = "Viral Video Finder"
            st.rerun()
        if st.button("Save niche idea for automation"):
            from modules.intelligence import Intelligence
            title = idea["first_video"] if idea and target==selected else target
            item = Intelligence(cfg).save(title[:250],q["region"],q["language"],"Niche Finder · "+target)
            st.success(f"Saved idea #{item}. See Saved ideas.")
        if idea and st.button("Open first idea in Video Studio"):
            st.session_state["research_topic"] = idea["first_video"]
            st.session_state["active_nav_page"] = "studio"
            st.rerun()


def research_form(cfg,service):
    with st.form("niche_query"):
        mode = st.radio("Research mode",["Compare niches","Discover micro-niches with AI"],horizontal=True)
        raw = st.text_area("প্রতি লাইনে একটি নিশ বা মূল বিষয় লিখুন · সর্বোচ্চ ৫টি",value=cfg.channel_niche,height=105)
        a,b,c = st.columns(3)
        region = a.selectbox("Market",list(REGIONS),index=list(REGIONS).index(cfg.trend_region) if cfg.trend_region in REGIONS else 2,
                             format_func=REGIONS.get)
        language = b.selectbox("Language",list(LANGUAGES),index=int(cfg.content_language!="Bangla"))
        days = c.selectbox("Published within",RESEARCH_DAYS,index=RESEARCH_DAYS.index(30),format_func=lambda n:f"{n} days")
        refresh = st.checkbox("Refresh data · skip the 6-hour cache")
        st.caption("প্রতি নিশে সর্বোচ্চ ২৫টি ভিডিও। নতুন অনুসন্ধানে YouTube ও Gemini কোটা ব্যবহার হতে পারে।")
        if st.form_submit_button("Run research",type="primary"):
            try:
                with st.spinner("ভিডিও, চ্যানেল ও AI মূল্যায়ন সংগ্রহ চলছে…"):
                    key = service.run(raw.splitlines(),region,language,days,mode.startswith("Discover"),refresh)
                return key
            except ValueError as exc:
                st.error(str(exc))
                return
