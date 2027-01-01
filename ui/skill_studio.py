"""Manage versioned creative instructions and review a 3D storyboard before rendering."""
import hashlib
import json
import time
import uuid
import zipfile
from dataclasses import replace

import streamlit as st

from modules.gemini_client import GeminiBrain
from modules.video_skills import Skill, catalog, history, read_pack, save, restore, set_default
from ui.skill_learning import chooser,marketplace,local_reference,learning_panel
from modules import skill_video as film


def brain(cfg):
    if not cfg.gemini_api_key:
        raise ValueError("Settings থেকে Gemini API key যোগ করুন।")
    return GeminiBrain(cfg.gemini_api_key,cfg.gemini_model,timeout_ms=100000, db_path=cfg.db_path)


def activate(key):
    st.session_state.active_nav_page = "skills"
    st.session_state.skill_choice = key


def studio_selector(cfg):
    packs = catalog(cfg.db_path)
    key = chooser(cfg,packs)
    if key in packs and packs[key].mode != "standard":
        st.info("এই স্কিলের জন্য আলাদা ধাপে রেফারেন্স ও প্রিভিউ যাচাই করতে হয়।")
        st.button("Open in Skill Studio", on_click=activate, args=(key,), type="primary")
        st.stop()
    if key in packs:
        st.caption(f"Revision {packs[key].revision} · স্ক্রিপ্ট ও দৃশ্যের নির্দেশনা Gemini-তে পাঠানো হবে।")
    return key


def open_standard(key):
    st.session_state.video_pack=key
    st.session_state.active_nav_page="studio"


def create(cfg,name,body,mode):
    pack = Skill(uuid.uuid4().hex,name,body,mode)
    save(cfg.db_path,pack)
    st.session_state.next_skill = pack.key
    st.rerun()


def manage(cfg,packs):
    with st.expander("Add skill · ZIP, MD, TXT, JSON অথবা লিখে দিন", icon=":material/add_circle:"):
        upload = st.file_uploader("Skill file · UTF-8, maximum 120 KB of text",type=["zip","md","txt","json"])
        text = read_pack(upload.name,upload.getvalue()) if upload else ""
        name = st.text_input("Skill name",value=upload.name.rsplit(".",1)[0] if upload else "")
        mode = st.selectbox("Workflow",["standard","3d","analysis"],
                            format_func=lambda m:{"standard":"Video Studio · script and visuals","3d":"Guided CPU 3D","analysis":"Reference style analysis"}[m])
        body = st.text_area("Instructions",value=text,height=200,key="new_"+hashlib.sha256(text.encode()).hexdigest())
        st.caption("ZIP থেকে শুধু নির্দেশনা ও রেফারেন্স টেক্সট পড়া হয়। কোড চালানো হয় না। ব্যক্তিগত তথ্য বা API key দেবেন না।")
        if st.button("Save new skill",type="primary"):
            create(cfg,name,body,mode)
    with st.expander("Automatic use · Video Studio, assistant jobs & scheduled scripts"):
        k=chooser(cfg,packs,default=True)
        st.caption("নতুন স্ক্রিপ্টের জন্য প্রযোজ্য। 3D ও রেফারেন্স বিশ্লেষণে আলাদা অনুমোদন লাগে।")
        if st.button("Save default"):
            set_default(cfg.db_path,k)
            st.success("Saved")


def style_lab(cfg,pack):
    st.subheader("Channel style analysis")
    channel=st.text_input("YouTube channel URL or @handle · optional")
    notes=st.text_area("Reference notes · ভাষা, ক্যামেরা, কাট, রং বা অ্যানিমেশন")
    files=st.file_uploader("Reference screenshots · up to 5",type=["png","jpg","jpeg","webp"],accept_multiple_files=True)
    clip=st.file_uploader("Reference MP4 · up to 10 MB",type=["mp4"])
    if st.button("Analyze with Gemini",type="primary"):
        if not (notes.strip() or files or clip or channel.strip()) or len(files)>5:
            raise ValueError("চ্যানেল, নোট অথবা সর্বোচ্চ ৫টি স্ক্রিনশট দিন।")
        if channel.strip():
            from modules.intelligence import channel_uploads
            if not cfg.youtube_api_key:
                raise ValueError("চ্যানেলের তথ্য পেতে YouTube API key লাগবে। শুধু স্ক্রিনশট দিয়েও বিশ্লেষণ করতে পারেন।")
            rows=channel_uploads(cfg.youtube_api_key,channel.strip(),10000,time.time())
            if not rows:
                raise ValueError("No public videos found.")
            notes+="\nMetadata sample of up to 30 recent uploads, ranked by views: "+json.dumps(sorted(rows,key=lambda r:-r["views"]))
        st.session_state["style_"+pack.key]=film.analyze(brain(cfg),pack,notes,[f.getvalue() for f in files],clip.getvalue() if clip else None)
    result=st.session_state.get("style_"+pack.key)
    if result:
        st.write(result.summary_bn)
        for name,body in [("SKILL.md",result.instructions),("asset-pack.md",result.asset_pack),("script-prompt.md",result.script_prompt)]:
            st.download_button(name,body,file_name=name)
        name=st.text_input("Save style as",value="My channel style")
        if st.button("Add this style to Video Studio"):
            create(cfg,name,"\n\n".join([result.instructions,result.asset_pack,result.script_prompt]),"standard")


def guided(cfg,pack):
    available = {k:p for k,p in catalog(cfg.db_path).items() if p.mode=="standard"}
    extras = st.multiselect("3D প্রিভিউর জন্য সহায়ক স্কিল",list(available),max_selections=3,
                            format_func=lambda k:available[k].name,key="extra_"+pack.key) if available else []
    trace = [dict(key=p.key,name=p.name,revision=p.revision) for p in [pack,*[available[k] for k in extras]]]
    if extras:
        pack = replace(pack,body=pack.body+"\nSupporting style references only:\n"+
                       "\n".join(available[k].context() for k in extras))
    trace_id = hashlib.sha256(json.dumps(trace).encode()).hexdigest()[:18]
    state=st.session_state.setdefault("work_"+trace_id,{})
    st.info("স্থানীয় CPU রেন্ডার · বক্স, সিলিন্ডার ও গোলক দিয়ে সরল 3D মডেল, ক্যামেরা ও ছায়া। ফটোরিয়াল PBR বা HDRI নেই। চূড়ান্ত রেন্ডারের আগে দৃশ্য যাচাই করুন।")
    explainer=pack.key=="explainer"
    if st.button("৭টি বাংলা আইডিয়া তৈরি করুন"):
        state["ideas"]=brain(cfg).generate_structured(prompt=pack.context()+"\nSeven original high-CTR Bangla ideas with a two-line description each.",schema=film.Ideas).ideas
    idea=st.selectbox("Idea",[""]+state.get("ideas",[]),format_func=lambda s:s or "Custom topic")
    topic=st.text_input("ভিডিওর বিষয়",value=idea or st.session_state.get("studio_topic",""),key=f"topic_{pack.key}_{idea}")
    left,right=st.columns(2)
    wide=left.selectbox("Format", [False] if explainer else [False,True],format_func=lambda v:"16:9 · 1080p" if v else "9:16 · 1080p")
    length=right.number_input("Target seconds",10,600,45 if explainer else 90,5)
    notes=st.text_area("যাচাই করা তথ্য, উৎস ও দৃশ্যের নির্দেশনা",key="notes_"+pack.key)
    fmt="long" if wide else "short"
    if st.button("বাংলা স্ক্রিপ্ট তৈরি করুন",type="primary"):
        if not topic.strip():
            raise ValueError("বিষয় লিখুন।")
        from modules.skill_learning import examples,guidance
        with st.spinner("Writing script…"):
            story=brain(cfg).generate_structured(prompt=pack.context()+examples(cfg.db_path,fmt)+guidance(cfg,fmt)+f"\nTopic: {topic}. Evidence: {notes}. "
                f"Write an original {length}s Bangla narration, about {round(length*2.35)} words, "
                f"{min(32,max(3,length//5))} shots, one paragraph each, 3 hooks, flag unverified facts. No branding.",
                schema=film.Story)
        state["story"]=story
        state["generated_for"]=(topic.strip(),fmt)
        state["draft_id"]=uuid.uuid4().hex
    story=state.get("story")
    if story:
        st.write(story.title)
        with st.expander("৩টি হুক ও যাচাইয়ের তালিকা"):
            for line in story.hooks+story.facts_to_check:
                st.text(line)
    text=st.text_area("স্ক্রিপ্ট · প্রতি লাইনে একটি দৃশ্য",value="\n".join(story.narration) if story else "",
        height=190,key="script_"+trace_id+state.get("draft_id",""))
    st.download_button("Download voice script",text,file_name="voice-script.txt",disabled=not text.strip())
    voice=st.file_uploader("নিজের ভয়েসওভার · MP3 / WAV" + (" (required)" if pack.key=="documentary" else " · খালি রাখলে AI voice"),type=["mp3","wav"])
    sub=st.file_uploader("SRT · থাকলে এর লেখা ও সময় ব্যবহার হবে",type=["srt"])
    cues=film.read_srt(sub.getvalue()) if sub else None
    if voice and not cues and st.button("Transcribe voice with Gemini · replace script"):
        state["story"]=film.transcribe(brain(cfg),voice.getvalue(),voice.name)
        state.pop("generated_for",None)
        state["draft_id"]=uuid.uuid4().hex
        st.rerun()
    if cues and not voice:
        raise ValueError("SRT ব্যবহার করতে ভয়েসওভার দিন।")
    if cues:
        n=min(32,len(cues))
        lines=[" ".join(c.text for c in cues[i*len(cues)//n:(i+1)*len(cues)//n]) for i in range(n)]
        st.text("\n".join(lines))
    else:
        lines=[x.strip() for x in text.splitlines() if x.strip()]
        if voice:
            st.caption("SRT ছাড়া শব্দসংখ্যা ধরে সময় ভাগ করা হবে।")
        if story and state.get("generated_for")==(topic.strip(),fmt) and len(lines)<=32:
            from modules.skill_learning import narration_changes
            from ui.skill_learning import review_changes
            review_changes(cfg,fmt,narration_changes(story.narration,lines))
    refs=st.file_uploader("Style reference · সর্বোচ্চ ৫টি ফ্রেম",type=["jpg","jpeg","png","webp"],accept_multiple_files=True)
    clip=st.file_uploader("Reference MP4 · up to 10 MB",type=["mp4"])
    if len(refs)>5:
        raise ValueError("সর্বোচ্চ ৫টি ফ্রেম দিন।")
    fingerprint=hashlib.sha256(json.dumps([topic,notes,wide,lines,length]).encode())
    for file in [voice,sub,clip,*refs]:
        if file:
            fingerprint.update(file.getvalue())
    key=fingerprint.hexdigest()
    if st.button("Approve script & build 3D preview",disabled=not lines):
        if not 1<=len(lines)<=32:
            raise ValueError("১ থেকে ৩২টি দৃশ্য দিন।")
        client=brain(cfg)
        with st.spinner("Planning geometry and rendering previews…"):
            style=film.analyze(client,pack,notes,[f.getvalue() for f in refs],clip.getvalue() if clip else None).instructions if refs or clip else ""
            shots=film.plan(client,pack,topic,lines,notes+" "+style)
            frames=film.previews(shots,wide)
            state.update(key=key,shots=shots,frames=frames,output=None)
    if state.get("key")!=key:
        return
    for i,(shot,image) in enumerate(zip(state["shots"],state["frames"])):
        if i%3==0:
            columns=st.columns(3)
        columns[i%3].image(image,caption=f"{i+1}. {shot.subject}",width="stretch")
    st.download_button("Download scene plan",json.dumps([s.model_dump() for s in state["shots"]],ensure_ascii=False,indent=2),file_name="scene-plan.json")
    if pack.key=="documentary" and not voice:
        st.warning("ডকুমেন্টারি রেন্ডারের জন্য ভয়েসওভার আপলোড করুন।")
        return
    if st.button("Approve scenes & render locally · 1080p MP4",type="primary"):
        progress=st.progress(0)
        settings=replace(cfg,dry_run=True,content_language="Bangla",tts_voice=cfg.tts_voice if cfg.tts_voice.startswith("bn-") else "bn-BD-NabanitaNeural")
        state["output"]=film.render(settings,pack,state["shots"],lines,wide,voice.getvalue() if voice else None,cues,progress.progress,
            title=story.title if story else topic.strip(),topic=topic.strip(),skills=trace)
        progress.empty()
    if state.get("output"):
        folder=state["output"]
        st.video(str(folder/"film.mp4"))
        for f in ("film.mp4","subtitles.srt","storyboard.json"):
            with (folder/f).open("rb") as stream:
                st.download_button(f,stream,file_name=f"{folder.name}_{f}")


def render_skills(cfg):
    st.caption("নির্দেশনা সেভ করে বারবার ব্যবহার করুন। এটি মডেল ফাইন-টিউনিং নয়। AI বাটন চাপলে নির্বাচিত নির্দেশনা ও রেফারেন্স Gemini-তে পাঠানো হয়।")
    packs=catalog(cfg.db_path)
    if "next_skill" in st.session_state:
        st.session_state.skill_choice=st.session_state.pop("next_skill")
    try:
        marketplace(cfg,packs)
        manage(cfg,packs)
        local_reference(cfg)
        learning_panel(cfg)
        if st.session_state.get("skill_choice") not in packs:
            st.session_state.pop("skill_choice",None)
        key=st.selectbox("Choose skill",list(packs),key="skill_choice",format_func=lambda k:packs[k].name)
        pack=packs[key]
        st.caption(f"{pack.mode.upper()} · Revision {pack.revision}")
        with st.expander("Edit instructions · নিজের নিয়ম শেখান"):
            body=st.text_area("Skill instructions",value=pack.body,height=320,key=f"edit_{key}_{pack.revision}")
            st.download_button("Export instructions",body,file_name="SKILL.md")
            if pack.revision>1:
                versions=history(cfg.db_path,key)
                old=st.selectbox("Earlier revision",versions[:-1],format_func=lambda v:f"Revision {v.revision}")
                from difflib import unified_diff
                st.code("\n".join(unified_diff(old.body.splitlines(),pack.body.splitlines(),
                    fromfile=f"v{old.revision}",tofile=f"v{pack.revision}",lineterm="")),language="diff")
                st.download_button("Download earlier revision",old.body,file_name=f"skill-v{old.revision}.md")
                if st.button("Restore as new revision"):
                    restore(cfg.db_path,pack,old.revision)
                    st.rerun()
            if st.button("Save revision"):
                save(cfg.db_path,replace(pack,body=body))
                st.rerun()
        if pack.mode=="analysis":
            style_lab(cfg,pack)
        elif pack.mode=="3d":
            guided(cfg,pack)
        else:
            st.button("Use in Video Studio",type="primary",on_click=open_standard,args=(key,))
    except (ValueError,zipfile.BadZipFile,NotImplementedError) as exc:
        st.error(str(exc)[:300])
    except Exception as exc:
        st.error(f"{type(exc).__name__} · কাজ শেষ হয়নি। ফাইল, AI সংযোগ ও রেন্ডার সেটআপ যাচাই করুন।")
