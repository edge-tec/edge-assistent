"""Interactive comparisons using saved evidence only until the user runs research."""
import json

import streamlit as st

from modules.niche_research import Research
from modules.niche_scoring import (
    ACTIONS, LABELS, PROFILES, PUBLIC, history_for, load_weights, profile_name,
    ranking, save_weights, validate,
)
from ui.niche_research import research_form, score_label


def controls(db):
    saved = load_weights(db)
    options = [*PROFILES, "Custom"]
    choice = st.selectbox("Scoring profile", options, index=options.index(profile_name(saved)),
                          key="score_profile")
    if choice == "Custom":
        columns = st.columns(3)
        weights = {k:columns[i % 3].number_input(LABELS[k], 1, 94, saved[k], key="weight_"+k)
                   for i,k in enumerate(saved)}
        st.caption(f"Allocated · {sum(weights.values())}/100")
        try:
            validate(weights)
        except ValueError as exc:
            st.warning(str(exc))
            return
    else:
        weights = PROFILES[choice]
    public = sum(weights[k] for k in PUBLIC)
    st.caption(f"YouTube sample · {public} pts   /   AI estimates · {100-public} pts   ·   "
               "প্রোফাইল বদলালে একই নমুনা থেকে আবার স্কোর হিসাব হবে।")
    if st.button("Save as default for dashboard & AI Assistant", disabled=weights == saved):
        save_weights(db,weights)
        st.success("Default saved. Niche Finder retains its Balanced baseline.")
    return weights


def details(item, weights):
    a,b,c = st.columns(3)
    a.metric("Available points",score_label(item))
    for col, label, prefix in [(b,"YouTube sample","public"),(c,"AI estimates","ai")]:
        value = item[prefix+"_score"]
        col.metric(label, f"{value:g}/{item[prefix+'_max']}" if value is not None else "—")
    st.caption(f"{item['videos']} videos · {item['channels']} channels · "
               f"{item['small']}/{item['known']} known channels under 10K · "
               f"{item['recent']} recent / {item['older']} older videos")
    if item["median_daily"] is not None:
        st.caption(f"Median views/day · {item['median_daily']:,.1f}" +
                   (f"   ·   Recent vs older pace · {item['ratio']:.2f}×" if item["ratio"] is not None else ""))
    if item["missing"]:
        st.warning("Unranked · missing " + ", ".join(LABELS[k] for k in item["missing"]))
    if item["flags"]:
        st.warning(" · ".join(item["flags"]))
    for k,cap in weights.items():
        value = item["points"].get(k)
        label = ("YouTube" if k in PUBLIC else "AI") + " · " + LABELS[k]
        if value is None:
            st.caption(label+" · insufficient evidence")
        else:
            st.progress(value/cap,text=f"{label} · {value:g}/{cap}")
    if item["weakest"]:
        st.caption("Strongest · "+LABELS[item["strongest"]]+"   /   Lowest · "+LABELS[item["weakest"]])
        st.info(ACTIONS[item["weakest"]])


def render_scores(service,save_topic,switch):
    st.markdown("### AI Niche Scoring System")
    research = Research(service.cfg)
    reports = dict(research.history())
    with st.expander("New comparison · up to 5 niches",expanded=not reports):
        new = research_form(service.cfg,research)
    if new:
        reports = dict(research.history())
    requested = new or st.session_state.pop("scoring_next",None)
    if requested in reports:
        st.session_state["score_report"] = requested
    elif st.session_state.get("score_report") not in reports:
        st.session_state.pop("score_report",None)
    with st.expander("How scores work"):
        st.write("Demand uses median daily views (5 × log10(1 + views/day), capped at 25, ≥5 videos). "
                 "Opportunity uses the share of channels under 10K subscribers (≥5 known). "
                 "Growth compares median daily views in the newer and older halves (≥3 each, positive older median), "
                 "using ratio / (1 + ratio). These are sample signals, not search volume or subscriber growth.")
        st.write("AI estimates revenue potential, longevity, automation and licensing feasibility. "
                 "Verify costs and permissions separately. Each factor scales to its profile weight. "
                 "Incomplete samples stay unranked. Review flags override recommendations. "
                 "75+ pilot · 55–74.9 narrow the topic · below 55 lower priority.")
    weights = controls(service.db)
    if not weights or not reports:
        return
    def label(k):
        r = reports[k]
        q = r["query"]
        return f"#{k} · {r['created'][:16]} UTC · {q['region']} · {q['language']} · {q['days']} days · {q['names'][0]}"
    key = st.selectbox("Niche report",list(reports),format_func=label,key="score_report")
    report = reports[key]
    q = report["query"]
    for note in report["notes"]:
        st.warning(note)
    scores = ranking(report,weights)
    st.dataframe([{"Rank":r["rank"],"Niche":r["name"],"Score":score_label(r),"Decision":r["status"],
                   "Videos":r["videos"],"Channels":r["channels"]} for r in scores],hide_index=True,width="stretch")
    st.download_button("Download scoring report",json.dumps(dict(report_id=key,created=report["created"],
        query=q,notes=report["notes"],profile=profile_name(weights),weights=weights,results=scores),
        ensure_ascii=False,indent=2),f"niche-scores-{key}.json","application/json")
    by_name = {r["name"]:r for r in scores}
    name = st.selectbox("Score breakdown",list(by_name),key=f"detail_{key}")
    item = by_name[name]
    details(item,weights)
    row = next(r for r in report["results"] if r["name"]==name)
    idea = row["idea"]
    if idea:
        st.write(idea["rationale"])
        st.write("Risk · "+idea["risk"])
        st.write("First video · "+idea["first_video"])
    others = [r["name"] for r in scores if r["rank"] and r["name"]!=name]
    if item["rank"] and others:
        other = st.selectbox("Compare against",others)
        rival = by_name[other]
        st.dataframe([{"Factor":LABELS[k],"Selected":item["points"][k],"Other":rival["points"][k],
                       "Difference":round(item["points"][k]-rival["points"][k],1)} for k in weights],
                     hide_index=True,width="stretch")
    history = history_for(reports,key,name,weights)
    with st.expander("Score history · same market, language, window and rubric"):
        if len(history)>1:
            st.metric("Last complete score",history[-1]["score"],f"{history[-1]['score']-history[-2]['score']:+.1f}")
            st.line_chart(history,x="report",y=["score","youtube","ai"])
            st.dataframe(history,hide_index=True)
        else:
            st.caption("একই সেটিংসে অন্তত দুটি পূর্ণাঙ্গ রিপোর্ট প্রয়োজন।")
    if st.button("Find videos in this niche"):
        st.session_state["video_research_seed"] = {**q,"topic":name}
        switch("Viral Video Finder")
    save_topic(service,idea["first_video"] if idea else name,q,"Opportunity Score · "+name,f"score_{key}_{name}")
