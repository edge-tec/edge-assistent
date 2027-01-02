"""Persistent channel controls for the Studio worker."""
from dataclasses import replace
from datetime import datetime
import time
from zoneinfo import ZoneInfo

import streamlit as st

from modules.studio_plans import Plan, Plans


def check_gemini(settings):
    from google import genai
    from modules.gemini_limits import category
    from modules.meter import measured

    key = settings.active_gemini_key()
    if not key:
        st.warning("No available Gemini key. Check credentials and quota.")
        return
    try:
        with genai.Client(api_key=key, http_options={"timeout":15000,"retry_options":{"attempts":1}}) as client:
            result = measured(client.models.generate_content, _key=key, _db_path=settings.db_path,
                              model=settings.gemini_model, contents="Reply with just OK.",
                              config={"max_output_tokens":64})
            if (result.text or "").strip().upper() == "OK":
                st.success(f"Gemini API verified · {settings.gemini_model}")
            else:
                st.warning("Gemini returned an unexpected response.")
    except Exception as exc:
        st.error(f"Gemini check failed · {category(exc)}")


def schedule(settings):
    service = Plans(settings)
    saved = {p.target:p for p,_ in service.list()}
    with service.ops.db() as db:
        stopped = service.stopped(db)
        active = dict(db.execute("SELECT target,niche FROM channel_focus f JOIN studio_plans p USING(target) WHERE f.options=json_extract(p.config,'$.niche')"))
        version = db.execute("SELECT value FROM ops_state WHERE key='channel_worker'").fetchone()
        heartbeat = db.execute("SELECT value FROM ops_state WHERE key='studio_heartbeat'").fetchone()
    left,right = st.columns([3,1])
    left.markdown("#### Production schedule")
    ready = heartbeat and time.time()-float(heartbeat[0]) < 90
    left.caption(" · ".join(["Paused" if stopped else "Worker online" if ready else "Waiting for worker",
                            "Dry run" if settings.dry_run else "Live",
                            "OAuth file present" if settings.youtube_token_file.is_file() else "OAuth missing"]))
    if active:
        st.dataframe([{"Channel":saved[t].channel,"Locked niche":n} for t,n in active.items()],hide_index=True)
    if not version or time.time()-float(version[0])>90:
        st.warning("নতুন চ্যানেল ওয়ার্কার সাড়া দিচ্ছে না। Mac-এ Restart.command চালান।")
    if right.button("Resume schedules" if stopped else "Emergency stop",type="primary"):
        service.halt(not stopped)
        st.rerun()
    st.caption("Stop prevents new scheduled work and uploads at the next checkpoint. Transfers already sent to YouTube cannot be recalled.")
    with st.expander("Channel settings and publishing",expanded=not saved):
        if st.button("Test Gemini API", help="Send one short request to the configured model. Uses API quota."):
            check_gemini(settings)
        selection = st.selectbox("Saved channel",[*saved,"New channel"],format_func=lambda x:
                                 f"{saved[x].channel} · {x}" if x in saved else x)
        p = saved.get(selection,Plan(settings.youtube_channel_id,"",settings.channel_niche,
                                     provider="gemini",minimum=480,maximum=600,short="0 12 * * *"))
        with st.form("schedule_"+selection):
            a,b = st.columns(2)
            with a:
                target = st.text_input("Channel ID",p.target,disabled=selection in saved).strip()
                channel = st.text_input("Channel name",p.channel)
                niche = st.text_area("চ্যানেলের নিশ",p.niche,help="একই নিশের বিকল্প নাম কমা দিয়ে লিখুন। যেমন ক্রিকেট, cricket। আলাদা লাইনে সর্বোচ্চ পাঁচটি নিশ দিলে প্রথমবার ট্রেন্ড দেখে একটি স্থির হবে। তালিকা বদলালে আবার বাছাই হবে।").strip()
                countries = st.text_input("Countries",p.countries)
                audience = st.text_input("Audience",p.audience)
                language = st.selectbox("Language",["Bangla","English"],index=int(p.language=="English"))
                voice = st.text_input("Voice model",p.voice,help="বাংলা ভিডিওতে bn-BD-NabanitaNeural অথবা bn-BD-PradeepNeural ব্যবহার করুন।")
                style = st.text_input("Production style",p.style)
                provider = st.text_input("Preferred AI provider",p.provider)
                if provider.strip().lower() in ("","gemini"):
                    st.caption(f"Gemini · {settings.gemini_model} · " + ("Key configured" if settings.all_gemini_keys() else "Key missing"))
                calls = st.number_input("AI calls per job including retries (0 uses global limits only)",0,100,p.ai_calls)
            with b:
                zone = st.text_input("Time zone",p.zone)
                st.caption("Use five-field cron. Leave either schedule blank to disable it. Daily 6 PM = 0 18 * * * · Monday = 0 18 * * mon · Monthly = 0 18 1 * *")
                long = st.text_input("Long videos",p.long)
                short = st.text_input("Shorts",p.short)
                short_seconds = st.number_input("Shorts / Reels · seconds",10,180,p.short_seconds)
                st.caption("বাংলাদেশ সময় অনুযায়ী দৈনিক দুপুর ১২টা = 0 12 * * * । লং ভিডিওর জন্য ৪৮০–৬০০ সেকেন্ড বা তার বেশি বেছে নিন।")
                lead = st.number_input("Start production early (minutes)",1,1440,p.lead)
                reserve = st.number_input("Additional future slots per format",0,5,p.reserve)
                daily = st.number_input("Daily limit across formats",1,30,p.daily)
                minimum = st.number_input("Long video minimum seconds",1,3600,p.minimum)
                maximum = st.number_input("Long video maximum seconds",1,3600,p.maximum)
                threshold = st.number_input("Minimum QA score",90,100,p.threshold)
                playlist = st.text_input("Playlist ID",p.playlist)
            evidence = st.text_area("Trusted facts for AI review (sent to your AI provider)",p.evidence)
            approved = st.text_area("Pexels or Pixabay video page URLs with confirmed usage rights, one per line",p.approved_urls)
            kids = st.checkbox("Made for children",p.kids)
            synthetic = st.checkbox("Disclose altered or synthetic content",p.synthetic)
            enabled = st.checkbox("Enable scheduled production",p.enabled)
            publish = st.checkbox("Automatically upload publicly at the scheduled time",p.publish)
            st.caption("Saving replaces pending slots. Dry run prevents uploads. Provider charges may still apply.")
            if st.form_submit_button("Save channel schedule"):
                try:
                    if selection=="New channel" and target in saved:
                        raise ValueError("Choose the existing channel to edit its schedule")
                    if enabled and publish and settings.dry_run:
                        raise ValueError("Switch out of Dry Run before authorizing uploads.")
                    service.save(replace(p,target=target,channel=channel,niche=niche,countries=countries,
                        audience=audience,language=language,voice=voice,style=style,provider=provider,ai_calls=calls,
                        zone=zone,long=long.strip(),short=short.strip(),lead=lead,reserve=reserve,daily=daily,
                        minimum=minimum,maximum=maximum,short_seconds=short_seconds,threshold=threshold,playlist=playlist,evidence=evidence,
                        approved_urls=approved,kids=kids,synthetic=synthetic,enabled=enabled,publish=publish))
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
    rows = service.rows()
    if rows:
        st.dataframe([{"Channel":saved[r["target"]].channel,
                       "Local release":datetime.fromtimestamp(r["due"],ZoneInfo(saved[r["target"]].zone)).isoformat(),
                       "Format":r["kind"],"Topic":r["topic"],"Stage":r["state"],"Job":r["status"],
                       "Local only":bool(r["dry"]),"File":r["file"],"Error":r["error"],
                       "YouTube":("https://youtu.be/"+r["remote"]) if r["state"]=="PUBLISHED" else ""}
                      for r in rows],hide_index=True)
