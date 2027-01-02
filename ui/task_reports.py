"""Searchable production and delivery history backed by the job database."""
import json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from modules.ai_failover import configured_failover_providers
from modules.studio_plans import Plans


def stamp(value):
    return datetime.fromtimestamp(value,ZoneInfo("Asia/Dhaka")).strftime("%Y-%m-%d %H:%M:%S") if value else ""


def history(ops, query="", kind="", status="", page=1):
    with ops.db() as db:
        calendar = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='video_schedule'").fetchone()
        join = "LEFT JOIN video_schedule v ON v.job=j.id" if calendar else ""
        due = "coalesce(s.due,v.scheduled)" if calendar else "s.due"
        base = f"""WITH jobs AS (
          SELECT j.id,j.kind,j.format,j.dry,j.updated,j.tries,j.error,j.result,
            coalesce(nullif(s.topic,''),j.topic) AS topic,
            CASE WHEN j.status='done' AND s.job IS NOT NULL AND j.dry=0 THEN lower(s.state)
                 ELSE j.status END AS status,
            CASE WHEN j.status='retry' THEN j.due END AS retry_at,
            {due} AS scheduled,coalesce(s.state,q.stage,'') AS stage,s.file,s.remote
          FROM ops_jobs j LEFT JOIN studio_slots s ON s.job=j.id
          LEFT JOIN studio_queue q ON q.job=j.id {join})
          SELECT * FROM jobs WHERE (?='' OR kind=?) AND (?='' OR status=?)
          AND (instr(lower(topic),lower(?))>0 OR cast(id as text)=?)"""
        args = (kind,kind,status,status,query,query)
        counts = dict(db.execute("SELECT status,count(*) FROM ("+base+") GROUP BY status",args))
        rows = db.execute(base+" ORDER BY id DESC LIMIT 50 OFFSET ?",(*args,(page-1)*50))
        return counts,[dict(r) for r in rows]


@st.fragment(run_every=20)
def render_reports(settings):
    from ui.operations import signed_in
    signed_in()
    ops = Plans(settings).ops
    st.subheader("Task Reports · কাজের ইতিহাস")
    providers = [spec.label for spec in configured_failover_providers(settings)]
    if providers:
        st.caption("Configured backups · " + ", ".join(providers))
    else:
        st.warning("বিকল্প AI সেট করা নেই। AI Engines & Failover থেকে API বা লোকাল মডেল যোগ করুন।")
    a,b,c = st.columns([2,1,1])
    query = a.text_input("বিষয় বা কাজের নম্বর").strip()
    with ops.db() as db:
        kinds = [r[0] for r in db.execute("SELECT DISTINCT kind FROM ops_jobs ORDER BY kind")]
    kind = b.selectbox("কাজের ধরন",["",*kinds],format_func=lambda v:v or "সব")
    status = c.selectbox("অবস্থা",["","queued","running","retry","done","failed","review","cancelled",
                                   "publishing","ready","uploading","verifying","published","paused"],
                         format_func=lambda v:v or "সব")
    counts,rows = history(ops,query,kind,status)
    total = sum(counts.values())
    cols = st.columns(4)
    for col,label,value in zip(cols,["মোট","সম্পন্ন","পুনরায় চেষ্টা","যাচাই / ব্যর্থ"],
            [total,counts.get("done",0)+counts.get("published",0),counts.get("retry",0),
             counts.get("review",0)+counts.get("failed",0)]):
        col.metric(label,value)
    if not total:
        st.info("কোনো কাজ পাওয়া যায়নি।")
        return
    page = st.number_input("পৃষ্ঠা",1,(total+49)//50,1)
    if page > 1:
        _,rows = history(ops,query,kind,status,page)
    if not rows:
        return
    summary = [{"ID":r["id"],"Task":r["kind"],"Topic":r["topic"],"Status":r["status"],
                "Stage":r["stage"],"Attempts":r["tries"],"Scheduled":stamp(r["scheduled"]),
                "Next retry":stamp(r["retry_at"]),"Updated":stamp(r["updated"]),"Error":r["error"],
                "Dry run":bool(r["dry"])} for r in rows]
    st.caption("সময় বাংলাদেশ অনুযায়ী। প্রতি ২০ সেকেন্ডে হালনাগাদ হয়।")
    st.dataframe(summary,hide_index=True,width="stretch")
    selected = st.selectbox("বিস্তারিত রিপোর্ট", [r["id"] for r in rows])
    row = next(r for r in rows if r["id"]==selected)
    with ops.db() as db:
        record = db.execute("SELECT details FROM episode_research WHERE job=?",(selected,)).fetchone()
        research = json.loads(record[0]) if record else None
        events = [{"Time":stamp(r[0]),"Type":r[1],"Details":r[2]} for r in db.execute(
            "SELECT at,kind,detail FROM task_events WHERE job=? ORDER BY id",(selected,))]
    if events:
        st.dataframe(events,hide_index=True,width="stretch")
    try:
        result = json.loads(row["result"])
    except (ValueError,TypeError):
        result = row["result"]
    if research:
        with st.expander("নিশ ও ট্রেন্ড যাচাই"):
            st.json(research)
    if row["file"]:
        video = Path(row["file"]).resolve()
        if video.is_relative_to((Path(settings.output_dir).parent/"videos").resolve()) and video.is_file():
            if st.checkbox("সেভ করা ভিডিও চালান",key=f"report_play_{selected}"):
                captions = video.parent.parent/"08-Subtitles"/"subtitles.vtt"
                st.video(str(video),subtitles=str(captions) if row["format"]=="long" and captions.is_file() else None)
        else:
            st.warning("ভিডিও ফাইলটি এখন পাওয়া যাচ্ছে না।")
        st.code(row["file"],language="text")
    if row["status"]=="published" and row["remote"]:
        st.link_button("Open YouTube","https://youtu.be/"+row["remote"])
    if result:
        st.json(result) if isinstance(result,(list,dict)) else st.code(str(result),language="text")
    st.download_button("Download report",json.dumps(dict(task=row,events=events,result_data=result,research=research),
        ensure_ascii=False,indent=2),f"task-{selected}.json","application/json")
