"""Keyword explorer, SEO editing and explicit opt-in monitoring."""
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

from modules.intelligence import keyword_rows
from modules.keyword_seo import KeywordSEO, SEO_REGIONS, SEO_LANGUAGES, analyze, count_phrase
from modules.niche_research import REGIONS, LANGUAGES
from ui.youtube_research import stamp


def query_inputs(cfg,prefix):
    seed = st.session_state.get("seo_seed",{})
    region = seed.get("region",cfg.trend_region)
    language = seed.get("language",cfg.content_language)
    a,b,c = st.columns([2,1,1])
    term = a.text_input("Target keyword",value=seed.get("keyword",cfg.channel_niche)[:120],max_chars=120,key=prefix+"_term")
    region = b.selectbox("Market",list(SEO_REGIONS),index=list(SEO_REGIONS).index(region) if region in SEO_REGIONS else 2,
                         format_func=SEO_REGIONS.get,key=prefix+"_region")
    language = c.selectbox("Language",list(SEO_LANGUAGES),index=list(SEO_LANGUAGES).index(language) if language in SEO_LANGUAGES else 1,
                           key=prefix+"_language")
    return term.strip(),region,language


def go(page,query):
    st.session_state["seo_seed"] = query
    st.session_state["seo_next"] = page
    st.rerun()


def score(value):
    return "—" if value is None else f"{value}/100"


def explorer(seo):
    with st.form("seo_explorer"):
        args = query_inputs(seo.cfg,"explore")
        fresh = st.checkbox("Refresh · skip one-hour cache")
        st.caption("Up to 50 relevant uploads from the past 90 days. New searches use YouTube API quota.")
        if st.form_submit_button("Explore keyword",type="primary"):
            try:
                with st.spinner("Checking public results…"):
                    st.session_state["seo_sample"] = seo.explore(*args,refresh=fresh)
            except ValueError as exc:
                st.error(str(exc))
                return
    history = seo.history()
    if not history:
        st.info("প্রথমে একটি কিওয়ার্ড সার্চ করুন। API ছাড়া নিজের শিরোনাম ও বর্ণনা যাচাই করতে Title & Description খুলুন।")
        return
    def label(k):
        q = history[k]["query"]
        return f"{q['keyword']} · {q['region']} · {q['language']} · {stamp(history[k]['created'])} · #{k}"
    key = st.selectbox("Saved searches · Dhaka time",list(history),format_func=label,key="seo_sample")
    report = history[key]
    q,stats,rows = report["query"],report["stats"],report["rows"]
    if report["warning"]:
        st.warning(report["warning"])
    a,b,c,d = st.columns(4)
    a.metric("Demand estimate",score(stats["demand"]))
    b.metric("Difficulty estimate",score(stats["difficulty"]))
    c.metric("Median views/day",f"{stats['median_daily']:,.1f}")
    d.metric("Matching titles",f"{stats['exact_titles']} / {stats['videos']}")
    st.caption("স্কোর দুটি নমুনাভিত্তিক অনুমান। YouTube-এর মাসিক সার্চ সংখ্যা বা র‍্যাঙ্কিংয়ের নিশ্চয়তা নয়। ভিউ বিশ্বব্যাপী।")
    with st.expander("Scoring and comparison"):
        st.write("Demand uses 20 × log₁₀(1 + median daily views), capped at 100. Minimum five videos. New uploads count as at least one day old.")
        st.write("Difficulty gives equal weight to exact keyword coverage in titles and the share of known channels with 10,000+ subscribers. At least five known channels are required.")
        st.write(f"Known channels · {stats['known_channels']}   |   10K+ · {stats['large_channels']}")
        st.dataframe([dict(**r["query"],**r["stats"],checked=stamp(r["created"])) for r in history.values()],
                     hide_index=True,width="stretch")
    st.markdown("#### Related keywords")
    a,b = st.columns(2)
    mode = a.selectbox("Phrase type",["Related","Long-tail","Questions","All"])
    minimum = b.number_input("Minimum title count",min_value=1,max_value=50,value=1)
    phrases = [r for r in keyword_rows(rows,minimum) if
               {"Related":r["keyword"]!=q["keyword"].casefold() and " " in r["keyword"],
                "Long-tail":r["long_tail"],"Questions":r["question"],"All":True}[mode]]
    st.caption("Phrases from sampled titles · one vote per video · 3–4 words for long-tail. Share is a percentage of titles.")
    if phrases:
        st.dataframe(phrases,hide_index=True,width="stretch",column_config={"example":st.column_config.LinkColumn(display_text="Watch")})
    else:
        st.info("No matching phrases. Try a different filter or generate ideas in Title & Description.")
    choice = st.selectbox("Use keyword",list(dict.fromkeys([q["keyword"]]+[p["keyword"][:120] for p in phrases])))
    selected = dict(q,keyword=choice)
    a,b,c = st.columns(3)
    if a.button("Write or analyze SEO copy"):
        go("Title & Description",selected)
    if b.button("Track a video"):
        go("Ranking Tracker",selected)
    c.download_button("Export results",json.dumps({**report,"phrases":phrases},ensure_ascii=False,indent=2),
                      file_name=f"keyword-{key}.json",mime="application/json")
    with st.expander("Source videos"):
        st.dataframe([{"Video":r["title"],"Channel":r["channel"],"Views":r["views"],"Match":bool(count_phrase(r["title"],q["keyword"])),
                       "URL":r["url"]} for r in rows],hide_index=True,width="stretch",
                     column_config={"URL":st.column_config.LinkColumn(display_text="Watch")})


def editor(seo,service):
    term,region,language = query_inputs(seo.cfg,"editor")
    q = dict(keyword=term,region=region,language=language)
    brief = st.text_area("Video outline for Gemini",height=90,max_chars=2000,
                         placeholder="ভিডিওতে কী দেখাবেন এবং দর্শক কী জানতে পারবেন?")
    if st.button("Generate SEO titles, description and keywords",type="primary",disabled=not seo.cfg.gemini_api_key):
        try:
            st.session_state["seo_generated"] = (q,brief,seo.generate(term,region,language,brief))
        except ValueError as exc:
            st.error(str(exc))
    if not seo.cfg.gemini_api_key:
        st.caption("Gemini key required for generation. The editor works locally.")
    last,outline,plan = st.session_state.get("seo_generated",(None,None,None))
    if last==q and brief==outline:
        selected = st.radio("AI title options",plan["titles"])
        st.text(plan["description"])
        if st.button("Load selected title and description into editor"):
            st.session_state["seo_title"] = selected
            st.session_state["seo_description"] = plan["description"]
        st.caption("AI suggestions · verify facts and demand before use.")
        for field,label in [("related","Related keywords"),("long_tail","Long-tail keywords"),("questions","Questions")]:
            st.write(label+" · "+" · ".join(plan[field]))
        suggestion = st.selectbox("Check an AI suggestion",plan["related"]+plan["long_tail"]+plan["questions"])
        if st.button("Open suggestion in Explorer"):
            go("Explorer",dict(q,keyword=suggestion[:120]))
    st.markdown("#### Title & Description Analyzer")
    title = st.text_input("Video title",key="seo_title")
    description = st.text_area("Video description",height=145,key="seo_description")
    if not title and not description:
        return
    try:
        check = analyze(term,title,description)
    except ValueError as exc:
        st.warning(str(exc))
        return
    a,b,c = st.columns(3)
    a.metric("Editing checklist",score(check["score"]))
    b.metric("Title characters",check["title_chars"])
    c.metric("Description bytes",check["description_bytes"])
    st.caption("Editorial suggestions only. Review the copy against the actual video.")
    for item in check["checks"]:
        st.write(("✅ " if item["Pass"] else "○ ")+item["Check"])
    st.download_button("Download SEO copy",title+"\n\n"+description,file_name="youtube-copy.txt")
    if 2<=len(title.strip())<=100 and len(description.encode())<=5000:
        if region in REGIONS and language in LANGUAGES and st.button("Save title to automation ideas"):
            service.save(title,region,language,"SEO · "+term)
            st.success("Title saved to Saved ideas.")
        if st.button("Open title in Video Studio"):
            st.session_state["research_topic"] = title
            st.session_state["seo_copy"] = (title,description)
            st.session_state["active_nav_page"] = "studio"
            st.rerun()


def tracker(seo):
    st.caption("Track a specific video in the first 50 relevance-ordered YouTube API results, without a publication date filter. Personal search results can differ.")
    with st.form("add_seo_tracker"):
        args = query_inputs(seo.cfg,"tracker")
        url = st.text_input("YouTube video URL or ID")
        auto = st.checkbox("Check daily using the worker and YouTube API quota",value=False)
        if st.form_submit_button("Save tracking target"):
            try:
                st.session_state["rank_target"] = seo.add_target(*args,url,automatic=auto)
            except ValueError as exc:
                st.error(str(exc))
    targets = {t["id"]:t for t in seo.targets()}
    if not targets:
        return
    def label(k):
        t = targets[k]
        return f"{t['keyword']} · {t['region']} · {t['language']} · {t['video']}"
    key = st.selectbox("Tracking target",list(targets),format_func=label,key="rank_target")
    t = targets[key]
    daily = t["automatic"]
    st.caption(("Daily" if daily else "Manual")+" · "+t["status"]+
               (" · Next check after "+stamp(t["due"])+" Dhaka" if daily and t["due"] else ""))
    a,b,c = st.columns(3)
    if a.button("Check rank now",disabled=not seo.cfg.youtube_api_key):
        try:
            seo.check(key,manual=True)
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
    if b.button("Pause daily checks" if daily else "Enable daily checks"):
        seo.manage(key,"pause" if daily else "daily")
        st.rerun()
    if c.button("Reload observations"):
        st.rerun()
    if not seo.cfg.youtube_api_key:
        st.warning("YouTube API key missing. Rank checks are paused.")
    observations = seo.positions(key)
    if observations:
        last = observations[0]
        position = last["position"]
        previous = observations[1]["position"] if len(observations)>1 else None
        st.metric("Last observed position",f"#{position}" if position else f"Outside first {last['sample_size']}",
                  delta=previous-position if previous and position else None)
        st.caption("Positive change means an improved position. Failed requests do not change the last observation.")
        history = [{"Dhaka time":stamp(r["stamp"]),"Position":r["position"],"Results checked":r["sample_size"]} for r in observations]
        st.dataframe(history,hide_index=True,width="stretch")
        if len(observations)>1 and any(r["position"] for r in observations):
            st.line_chart([{"Time":datetime.fromtimestamp(r["stamp"],timezone.utc).astimezone(ZoneInfo("Asia/Dhaka")).replace(tzinfo=None),
                            "Rank":r["position"]} for r in reversed(observations)],x="Time",y="Rank")
        st.download_button("Export rank history",json.dumps({"target":t,"history":observations},ensure_ascii=False,indent=2),
                           file_name="keyword-ranks.json",mime="application/json")
    if st.checkbox("Remove this target and its observations",key=f"delete_rank_{key}") and st.button("Confirm removal"):
        seo.manage(key,"remove")
        st.rerun()


def render_seo(service,source,keywords):
    seo = KeywordSEO(service.cfg)
    if "next_sample" in st.session_state:
        st.session_state["seo_next"] = "Video sample"
    if "seo_next" in st.session_state:
        st.session_state["seo_mode"] = st.session_state.pop("seo_next")
    page = st.radio("Keyword tools",["Explorer","Title & Description","Ranking Tracker","Video sample"],
                    horizontal=True,key="seo_mode")
    if page=="Explorer":
        explorer(seo)
    elif page=="Title & Description":
        editor(seo,service)
    elif page=="Ranking Tracker":
        tracker(seo)
    else:
        data = source(service.cfg)
        if data:
            keywords(service,*data)
