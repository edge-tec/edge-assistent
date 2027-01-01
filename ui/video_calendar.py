"""Authenticated video inspection, channel selection and calendar."""
import calendar
import json
import sqlite3
import subprocess
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

from modules.output_media import list_output_videos
from modules.video_calendar import Calendar
from modules.video_checks import retention, retention_estimate


def destination(row):
    return f"{row['label']} · {row['platform']} · {row['target']}"


def manage_accounts(service):
    with st.expander("Publishing accounts · YouTube and Facebook"):
        st.caption("Default destinations come from Settings & Keys. Additional accounts are used only when selected for scheduled publishing. Credentials stay in the private credentials directory.")
        platform = st.radio("Platform",["youtube","facebook"],horizontal=True,key="calendar_platform")
        with st.form("add_channel_"+platform,clear_on_submit=True):
            label = st.text_input("Account label")
            target = st.text_input("YouTube channel ID" if platform=="youtube" else "Facebook Page ID")
            if platform=="youtube":
                token = st.file_uploader("Authorized OAuth token JSON for this channel",type=["json"])
            else:
                token = st.text_input("Page access token",type="password")
            if st.form_submit_button("Add account"):
                try:
                    secret = token.getvalue().decode() if platform=="youtube" and token else token or ""
                    service.add_account(platform,label,target,secret)
                    st.rerun()
                except sqlite3.IntegrityError:
                    st.error("Account already exists.")
                except (ValueError,OSError) as exc:
                    st.error(str(exc))
        for account in service.accounts():
            st.write(destination(account))
            if account["key"]=="default":
                continue
            key = account["key"]
            action = "disable" if account["active"] else "enable"
            st.caption("Disabling or removing an account cancels its queued posts.")
            left,right = st.columns(2)
            try:
                if left.button(action.title(),key=action+key):
                    service.manage(key,action)
                    st.rerun()
                if not account["active"] and right.button("Remove credentials",key="remove"+key):
                    service.manage(key,"remove")
                    st.rerun()
            except ValueError as exc:
                st.error(str(exc))


def month_view(service,zone):
    st.markdown("#### Publishing calendar")
    if not service.ops.health()["worker"]:
        st.warning("Worker offline. Start worker.py or the combined launcher for scheduled delivery.")
    st.caption("Jobs over 15 minutes late stop for rescheduling. Check the destination before repeating a delivery marked review.")
    selected = st.date_input("Choose a month",value=datetime.now(zone).date(),key="calendar_date")
    items = service.entries()
    days = {}
    visible = []
    for entry in items:
        stamp = datetime.fromtimestamp(entry["scheduled"],zone)
        if (stamp.month,stamp.year)!=(selected.month,selected.year):
            continue
        visible.append({"ID":entry["job"],"When":stamp.strftime("%d %b %H:%M"),"Account":destination(entry),
                        "Title":entry["title"],"Mode":"Test" if entry["dry"] else "Live",
                        "Status":entry["status"],"Result":entry["error"] or entry["result"]})
        if entry["status"]!="cancelled":
            days.setdefault(stamp.day,[]).append(entry)
    weeks = calendar.monthcalendar(selected.year,selected.month)
    grid = [{name:(f"{day} · {len(days[day])} posts" if day in days else str(day) if day else "")
             for name,day in zip(calendar.day_abbr,week)} for week in weeks]
    st.table(grid)
    if visible:
        st.dataframe(visible,hide_index=True,width="stretch")
        pending = [r for r in visible if r["Status"] in ("queued","retry")]
        if pending:
            item = st.selectbox("Pending delivery",pending,format_func=lambda r:f"#{r['ID']} · {r['When']} · {r['Account']}")
            if st.button("Cancel selected delivery"):
                service.ops.action(item["ID"],"cancel")
                st.rerun()
    else:
        st.caption("No scheduled deliveries for this month.")
    if st.button("Refresh calendar"):
        st.rerun()


def thumbnail_comparison(library, info):
    sha = info["sha"]
    choice_b = library.cover(sha,"B")
    if not choice_b.exists():
        st.caption("No distinct second thumbnail found. Reinspect older videos to generate alternatives.")
        return
    from modules.video_checks import digest
    marker = choice_b.with_suffix(".ai")
    generated = marker.exists() and marker.read_text()==digest(choice_b)
    trial = library.trial(sha)
    with st.expander("Thumbnail A/B · compare and select"):
        st.caption("Enter actual impressions and clicks manually. This comparison does not rotate thumbnails or modify existing posts.")
        columns = st.columns(2)
        for column, variant, second in zip(columns,"AB",[info["cover_second"],info.get("alternate_second")]):
            path = library.cover(sha,variant)
            column.image(str(path),width=200,caption="B · AI" if variant=="B" and generated else f"{variant} · {second or 0:.2f}s")
            column.download_button(f"Download {variant}",path.read_bytes(),file_name=f"cover-{variant}.jpg",mime="image/jpeg")
        with st.form("trial_"+sha):
            numbers = []
            for column,variant in zip(st.columns(2),"ab"):
                numbers.extend([column.number_input(label+" "+variant.upper(),min_value=0,
                    value=trial[field+"_"+variant],step=1) for label,field in [("Impressions","impressions"),("Clicks","clicks")]])
            choice = st.radio("Thumbnail for future YouTube uploads",["A","B"],horizontal=True,index=int(trial["selected"]=="B"))
            if st.form_submit_button("Save comparison and selection"):
                try:
                    library.save_trial(sha,choice,*numbers)
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
        from modules.studio_tools import ctr_range
        intervals = []
        for col, variant in zip(st.columns(2),"ab"):
            count = trial["impressions_"+variant]
            clicks = trial["clicks_"+variant]
            col.metric(f"CTR {variant.upper()}",f"{100*clicks/count:.2f}%" if count else "—")
            interval = ctr_range(count,clicks)
            if interval:
                intervals.append(interval)
                col.caption(f"95% Wilson · {interval[0]:.1%} – {interval[1]:.1%}")
        if len(intervals)==2:
            a,b = intervals
            winner = "A" if a[0]>b[1] else "B" if b[0]>a[1] else None
            st.caption(f"{winner} এগিয়ে। দর্শক ও সময় তুলনীয় কি না যাচাই করুন।" if winner else "ফলাফলের সীমা মিলে যাচ্ছে। আরও তথ্য প্রয়োজন।")


def render_calendar(cfg):
    service = Calendar(cfg)
    library = service.library
    st.subheader("Video Calendar")
    zone = ZoneInfo(st.selectbox("Time zone",["Asia/Dhaka","UTC","Europe/Athens","America/New_York","Europe/London"],key="post_zone"))
    manage_accounts(service)
    with st.expander("Audience retention · script guidance"):
        for fmt in ("short","long"):
            stats = retention(library.db,fmt)
            if stats:
                st.write(f"{fmt.title()} · {stats['percent']}% · {stats['videos']} uploads")
                st.write(stats["advice"])
                st.text(stats["best_hook"])
            else:
                st.caption(f"{fmt.title()} · Waiting for a retention snapshot with at least 10 views.")
    videos = list_output_videos(cfg.output_dir)
    if not videos:
        st.info("Render a video or add an MP4 to output/ to start.")
        month_view(service,zone)
        return
    chosen = st.selectbox("Video file",videos,format_func=lambda p:str(p.relative_to(cfg.output_dir)),key="calendar_source")
    relative = chosen.relative_to(cfg.output_dir).as_posix()
    if st.button("Inspect selected video",key="scan_one"):
        try:
            library.scan(chosen)
        except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
            st.error(f"Inspection failed · {type(exc).__name__}")
    if st.button("Inspect all local videos",key="scan_outputs"):
        with st.spinner("Checking frames and audio…"):
            for video in videos:
                try:
                    library.scan(video)
                except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
                    st.error(f"{video.name} · {type(exc).__name__}")
    info = library.details(relative)
    if info:
        cover = library.cover(info["sha"])
        left,right = st.columns([1,2])
        if cover.is_file():
            left.image(str(cover),width=200)
            left.download_button("Download thumbnail",cover.read_bytes(),file_name=chosen.stem+".jpg",mime="image/jpeg")
        right.metric("Technical score",f"{info['score']}/100")
        right.caption(f"{info['width']} × {info['height']} · {info['fps']} fps · {info['seconds']} s · mean audio {info['audio_db']} dB")
        right.caption("Checks five frames, full audio levels and stream duration differences. A high score does not establish originality or usage rights.")
        for issue in info["warnings"]:
            right.warning(issue)
        for issue in info["blockers"]:
            right.error(issue)
        for key,label in [("exact","Identical files"),("near","Similar frames")]:
            if info[key]:
                right.warning(label+" · "+", ".join(info[key]))
        if info["published"]:
            right.write("Previous deliveries",info["published"])
        if info["reused"]:
            st.warning("Stock footage also used in other local videos. Review before publishing.")
            st.dataframe(info["reused"],hide_index=True)
        thumbnail_comparison(library,info)
        estimate = retention_estimate(library.db,info)
        if estimate:
            st.metric("Estimated audience retention",f"{estimate['median']}%")
            st.caption(f"Historical middle 50% · {estimate['low']}–{estimate['high']}% across {estimate['videos']} similar-length uploads. Actual results may differ.")
        else:
            st.caption("Retention estimate needs five similar-length uploads with watch-time data and at least ten views each.")
        st.markdown("#### Source and rights review")
        st.caption("Local duplicate and provenance checks only. No Content ID search. Verify footage, music, voice and branding before scheduling.")
        st.json(info["sources"],expanded=False)
        with st.expander("Restricted sources · local copyright flags"):
            st.caption("A blocked video, soundtrack or stock clip stops scheduled delivery and holds matching automated uploads for review.")
            identifiers = library.identifiers(info["sha"],info["sources"])
            source = st.selectbox("Source ID",identifiers)
            with library.db.connect() as db:
                record = db.execute("SELECT reason FROM restricted_sources WHERE source=?",(source,)).fetchone()
            reason = st.text_input("Restriction reason",value=record[0] if record else "",key="restriction_"+source)
            if st.button("Save restriction · clear reason to unblock"):
                library.restrict(source,reason)
                st.rerun()
        with st.form("rights_"+info["sha"]):
            evidence = st.text_input("Ownership or license reference",value=info["evidence"] or "")
            if st.form_submit_button("Save review · empty clears approval"):
                library.rights(info["sha"],evidence)
                st.rerun()
        accounts = [a for a in service.accounts() if a["active"]]
        if not accounts:
            st.info("Add a channel or Page above to schedule delivery.")
        elif not info["evidence"] or info["blockers"]:
            st.warning("Document usage rights and resolve blocking quality issues before scheduling.")
        else:
            initial = datetime.now(zone)+timedelta(hours=1)
            meta = {}
            script = chosen.parent/"script.json"
            if chosen.parent!=cfg.output_dir and script.is_file():
                try:
                    meta = json.loads(script.read_text(encoding="utf-8"))
                except (ValueError,OSError):
                    pass
            with st.form("schedule_"+info["sha"]):
                title = st.text_input("Post title",value=meta.get("title") or chosen.stem.replace("_"," "),max_chars=100)
                desc = st.text_area("Post description",value=meta.get("description",""))
                targets = st.multiselect("Publish to",accounts,format_func=destination)
                a,b = st.columns(2)
                date = a.date_input("Publish date",value=initial.date())
                clock = b.time_input("Publish time · "+zone.key,value=initial.time().replace(second=0,microsecond=0),step=60)
                local = st.checkbox("Test only · no external delivery",value=True,disabled=cfg.dry_run)
                confirmed = st.checkbox("I reviewed this file, its rights and duplicate matches, and approve the selected destinations.")
                if st.form_submit_button("Schedule selected video",type="primary"):
                    try:
                        if not confirmed:
                            raise ValueError("Confirm the reviewed file and destinations.")
                        stamp = datetime.combine(date,clock,tzinfo=zone)
                        if stamp.utcoffset()!=stamp.replace(fold=1).utcoffset():
                            raise ValueError("Ambiguous or skipped local time. Select UTC.")
                        ids = service.schedule(relative,info["sha"],title,desc,targets,stamp.timestamp(),local)
                        st.success(f"Scheduled {len(ids)} deliveries · {stamp.isoformat(timespec='minutes')}")
                    except (ValueError,OSError) as exc:
                        st.error(str(exc))
    month_view(service,zone)
