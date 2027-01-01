"""YouTube research hub. New API calls require an explicit search or comparison."""
import json
import re
import streamlit as st

from modules.intelligence import Intelligence, keyword_rows, channel_rows, low_competition
from modules.niche_research import RESEARCH_DAYS, REGIONS, LANGUAGES
from modules.youtube_research import VideoResearch, WINDOWS, metrics, rank
from modules.operations import Ops
from ui.youtube_research import stamp, table, render_video_research
from ui.niche_research import render_research

PAGES = ["Niche Finder","Viral Video Finder","Low Competition Finder","Keyword Research & SEO",
         "Competitor Analysis","AI Niche Scoring System","Saved ideas"]


def switch(page):
    st.session_state["hub_next"] = page
    st.session_state["active_nav_page"] = "intelligence"
    st.rerun()


def save_topic(service,topic,query,source,key):
    with st.form("save_"+key):
        edited = st.text_input("Your original video idea",value=topic[:250],max_chars=250)
        st.caption(f"{query['region']} · {query['language']} · Saved ideas are available to the AI Assistant.")
        if st.form_submit_button("Save idea"):
            try:
                item = service.save(edited,query["region"],query["language"],source)
                st.success(f"Saved idea #{item} · Open Saved ideas to render.")
            except ValueError as exc:
                st.error(str(exc))


def saved_ideas(service):
    items = service.saved()
    if not items:
        st.info("Save a topic from your research to prepare a script or video.")
        return
    item = st.selectbox("Saved ideas",items,format_func=lambda r:f"#{r['id']} · {r['topic']} · {r['region']} · {r['language']}")
    st.caption(item["source"]+" · "+stamp(item["created"])+" Dhaka")
    profile = st.radio("Local render format",["short","reels","long"],horizontal=True)
    st.info("Queue local render uses your worker and configured providers. It does not publish. Studio opens the topic for manual editing with the current Studio settings.")
    a,b,c = st.columns(3)
    if a.button("Open in Video Studio"):
        st.session_state["research_topic"] = item["topic"]
        st.session_state["active_nav_page"] = "studio"
        st.rerun()
    if b.button("Queue local render",type="primary",disabled=not service.cfg.gemini_api_key):
        job = Ops(service.cfg).enqueue_research(item,profile)
        st.success(f"Local job #{job} · Follow progress in System & Jobs.")
    if not service.cfg.gemini_api_key:
        st.caption("Set your Gemini key to enable the render queue.")
    if c.button("Remove from saved",key=f"remove_{item['id']}"):
        service.remove(item["id"])
        st.rerun()


def source(cfg):
    videos = VideoResearch(cfg)
    history = videos.history()
    with st.expander("Search YouTube · up to 50 videos",expanded=not history):
        with st.form("hub_search"):
            topic = st.text_input("Topic or keyword",value=cfg.channel_niche,max_chars=120)
            a,b,c = st.columns(3)
            market = a.selectbox("Region",list(REGIONS),index=list(REGIONS).index(cfg.trend_region) if cfg.trend_region in REGIONS else 2)
            language = b.selectbox("Language",list(LANGUAGES),index=int(cfg.content_language!="Bangla"))
            days = c.selectbox("Published within",list(WINDOWS),index=list(WINDOWS).index(30),format_func=WINDOWS.get)
            st.caption("A new search uses API quota. Matching results are reused for 30 minutes.")
            if st.form_submit_button("Search videos"):
                try:
                    key = videos.search(topic,market,language,days,"Most relevant")
                    st.session_state["hub_report"] = key
                    history = videos.history()
                except ValueError as exc:
                    st.error(str(exc))
                    return None
    if not history:
        st.info("Run a search or use Viral Video Finder to collect a sample.")
        return None
    def label(k):
        q = history[k]["query"]
        return f"#{k} · {q['topic']} · {q['region']} · {q['language']} · {WINDOWS[q['days']]} · {stamp(history[k]['created'])}"
    if "next_sample" in st.session_state:
        st.session_state["hub_report"] = st.session_state.pop("next_sample")
    if st.session_state.get("hub_report") not in history:
        previous = st.session_state.get("current_video_sample")
        st.session_state["hub_report"] = previous if previous in history else next(iter(history))
    key = st.selectbox("Video sample · Dhaka time",list(history),key="hub_report",format_func=label)
    st.session_state["current_video_sample"] = key
    report = history[key]
    if report["warning"]:
        st.warning(report["warning"])
    rows = videos.enrich(report["rows"],report["created"])
    fmt = st.radio("Duration group",["All","≤ 180s","> 180s"],horizontal=True)
    if fmt!="All":
        rows = [r for r in rows if (r["seconds"]<=180)==(fmt=="≤ 180s")]
    if not rows:
        st.info("No videos in this duration group.")
        return None
    st.caption(f"{len(rows)} sampled videos · region and language influence search. View counts are global.")
    return key,report["query"],rows


def keywords(service,key,q,rows):
    a,b,c = st.columns(3)
    kind = a.selectbox("Keywords",["All phrases","Long-tail","Questions","Single words"])
    minimum = b.number_input("Minimum videos",min_value=1,max_value=50,value=2)
    term = c.text_input("Contains")
    words = [r for r in keyword_rows(rows,minimum) if term.casefold().strip() in r["keyword"]
             and {"All phrases":True,"Long-tail":r["long_tail"],"Questions":r["question"],
                  "Single words":" " not in r["keyword"]}[kind]]
    st.caption("Title phrases of 1–4 words. Share is the percentage of sampled titles using the phrase. Median VPH is lifetime pace. These are not search volumes.")
    if not words:
        st.info("Try reducing Minimum videos to 1 or changing the keyword filter.")
        return
    st.dataframe(words,hide_index=True,width="stretch",column_config={
        "example":st.column_config.LinkColumn(display_text="Watch"),"share":"Title share %"})
    st.download_button("Export keywords",json.dumps({"query":q,"keywords":words},ensure_ascii=False,indent=2),
                       file_name="keywords.json",mime="application/json")
    choice = st.selectbox("Explore keyword",[r["keyword"] for r in words])
    if st.button("Research this phrase in Viral Video Finder"):
        st.session_state["video_research_seed"] = {**q,"topic":choice}
        switch("Viral Video Finder")
    identity = (key,choice,tuple(row["id"] for row in rows))
    if st.button("Generate long-tail keywords and titles",disabled=not service.cfg.gemini_api_key):
        try:
            st.session_state["keyword_plan"] = (identity,service.expand(choice,q,rows))
        except ValueError as exc:
            st.error(str(exc))
    saved,ideas = st.session_state.get("keyword_plan",(None,[]))
    title = choice
    if saved==identity:
        st.caption("AI suggestions · verify the search intent and demand with a new video search.")
        st.dataframe(ideas,hide_index=True,width="stretch")
        idea = st.selectbox("Suggested title",ideas,format_func=lambda v:v["title"])
        title = idea["title"]
        if st.button("Check suggested keyword on YouTube"):
            st.session_state["video_research_seed"] = {**q,"topic":idea["phrase"]}
            switch("Viral Video Finder")
    save_topic(service,title,q,"Keyword Research · "+q["topic"],f"kw_{key}_{choice}")


def opportunities(service,key,q,rows):
    a,b,c = st.columns(3)
    ceiling = a.number_input("Subscribers below",min_value=1,value=10000)
    views = b.number_input("At least this many views",min_value=0,value=1000)
    ratio = c.number_input("Minimum views / subscribers",min_value=0.0,value=2.0,step=.5)
    matches = low_competition(rows,ceiling,views,ratio)
    known = {r["channel_id"] for r in rows if r["subscribers"]}
    hits = {r["channel_id"] for r in matches}
    st.caption("This filter measures how often smaller creators reached viewers in the sample. Hidden and zero subscriber counts are excluded.")
    a,b,c = st.columns(3)
    a.metric("Matching videos",len(matches))
    b.metric("Qualifying channels",f"{len(hits)} / {len(known)}")
    c.metric("Unknown or zero subscribers",sum(not r["subscribers"] for r in rows))
    if len(known)<5:
        st.warning("Fewer than five channels with known subscriber counts. Collect a larger sample before selecting a niche.")
    if matches:
        table(matches)
        terms = keyword_rows(matches,2)
        if terms:
            st.write("Repeated phrases among matching videos")
            st.dataframe(terms[:12],hide_index=True,width="stretch",column_config={"example":st.column_config.LinkColumn(display_text="Watch")})
        save_topic(service,q["topic"],q,"Low Competition Finder",f"low_{key}")
    else:
        st.info("No matches at these thresholds. Review the sample size and subscriber coverage.")


def competitors(service):
    from modules.trend_spy import TrendSpyEngine
    from ui.competitor_analysis import channel_detail, monitor_list
    st.subheader("Advanced Competitor Analysis")
    monitor_list(service.cfg)
    spy = TrendSpyEngine(service.cfg)
    mode = st.radio("Compare channels from",["YouTube channels","Video search sample"],index=int("next_sample" in st.session_state),horizontal=True,key="hub_competitor_mode")
    if mode=="YouTube channels":
        refs = [r["resolved_id"] or r["channel_ref"] for r in spy.list_competitors() if r["platform"]=="youtube"]
        with st.form("compare_channels"):
            raw = st.text_area("One @handle, channel URL or ID per line · up to five",value="\n".join(refs[:5]))
            own_ref = st.text_input("Your channel URL or @handle · optional",value=service.cfg.youtube_channel_id or "")
            signals = st.checkbox("Analyze thumbnails and comments on each competitor’s top three videos",value=True)
            days = st.selectbox("Upload window",RESEARCH_DAYS,index=RESEARCH_DAYS.index(30))
            st.caption("Checks up to 30 latest uploads per channel. Uses YouTube API quota.")
            if st.form_submit_button("Compare channels",type="primary"):
                try:
                    with st.spinner("Checking public uploads and channel evidence…"):
                        st.session_state["comparison_id"] = service.compare(raw.splitlines(),days,own_ref,signals)
                except ValueError as exc:
                    st.error(str(exc))
                    return
        history = service.comparisons()
        if not history:
            return
        key = st.selectbox("Saved channel scans",list(history),key="comparison_id",
            format_func=lambda k:f"#{k} · {stamp(history[k]['created'])} · {history[k]['days']} days")
        report = history[key]
        if report["failed"]:
            st.warning("Unavailable or no usable uploads · "+", ".join(report["failed"]))
        rows = rank([metrics(v,[]) for v in report["rows"]])
        q = {"topic":service.cfg.channel_niche,"region":service.cfg.trend_region,"language":service.cfg.content_language}
    else:
        data = source(service.cfg)
        if not data:
            return
        key,q,rows = data
    stats = channel_rows(rows)
    st.caption("Median gap uses sampled upload dates only. Engagement uses public likes plus comments divided by views. Top multiple requires three uploads.")
    st.dataframe(stats,hide_index=True,width="stretch",column_config={"best_url":st.column_config.LinkColumn(display_text="Watch")})
    options = [r for r in stats if mode!="YouTube channels" or r["channel_id"]!=report.get("own_id")]
    channel = st.selectbox("Channel details",options,format_func=lambda r:r["channel"]+" · "+r["channel_id"])
    subset = [r for r in rows if r["channel_id"]==channel["channel_id"]]
    topic = q["topic"]
    if mode=="YouTube channels":
        topic = channel_detail(service,key,report,rows,channel,subset,q)
    with st.expander("All sampled videos",expanded=mode!="YouTube channels"):
        table(subset)
    if re.fullmatch(r"UC[\w-]{22}",channel["channel_id"]) and st.button("Save channel to Trend Spy"):
        spy.add_competitor("youtube",channel["channel_id"],channel["channel"],q["topic"])
        st.success("Saved in Trend Spy & A/B.")
    save_topic(service,topic,q,"Competitor Analysis · "+channel["channel"],f"competitor_{key}_{channel['channel_id']}_{topic}")


def render_hub(cfg,save):
    service = Intelligence(cfg)
    st.subheader("YouTube Research & Niche Intelligence")
    if "hub_next" in st.session_state:
        st.session_state["hub_page"] = st.session_state.pop("hub_next")
    page = st.radio("Research tools",PAGES,horizontal=True,key="hub_page",label_visibility="collapsed")
    st.divider()
    if page=="Niche Finder":
        render_research(cfg,save)
    elif page=="Viral Video Finder":
        render_video_research(cfg)
    elif page=="Competitor Analysis":
        competitors(service)
    elif page=="AI Niche Scoring System":
        from ui.niche_scoring import render_scores
        render_scores(service,save_topic,switch)
    elif page=="Saved ideas":
        saved_ideas(service)
    elif page=="Keyword Research & SEO":
        from ui.keyword_seo import render_seo
        render_seo(service,source,keywords)
    else:
        data = source(cfg)
        if data:
            opportunities(service,*data)
