"""Optional controls for the existing studio and calendar."""
import json
import subprocess
from pathlib import Path

import streamlit as st

from modules.studio_tools import preflight,review,vertical,hardware,resolve_ffmpeg
from modules.script_generator import GeneratedScript
from modules.output_media import list_output_videos
from modules.video_checks import VideoLibrary


def reset_fields():
    for k in list(st.session_state):
        if k.startswith(("ms_n_","ms_vq_","ms_fq_","ms_art_","ms_ed_")):
            del st.session_state[k]


def recovery(cfg):
    folders = sorted((p.parent for p in cfg.output_dir.glob("*/pending.json")
                     if p.resolve().parent.parent==cfg.output_dir.resolve() and not p.is_symlink()
                     and not (p.parent/"temp").is_symlink()), reverse=True)
    if not folders:
        return
    with st.expander(f"অসমাপ্ত রেন্ডার · {len(folders)}"):
        folder = st.selectbox("রেন্ডার ফোল্ডার",folders,format_func=lambda p:p.name)
        try:
            data = json.loads((folder/"pending.json").read_text(encoding="utf8"))
            script = GeneratedScript.model_validate(data["script"])
            script._skills = data.get("skills",[])
            st.write(script.title)
            st.caption("আগের স্ক্রিপ্ট ফিরবে। মিল থাকা সম্পূর্ণ দৃশ্য আবার তৈরি হবে না। শুধু লোকাল রেন্ডার হবে।")
            if st.button("স্ক্রিপ্ট ও সেভ করা দৃশ্য ফিরিয়ে আনুন"):
                reset_fields()
                if data.get("transition") in ("auto","cut","fade","dissolve"):
                    st.session_state["studio_transition"] = data["transition"]
                if data.get("language") in (cfg.content_language,"Bangla","English"):
                    st.session_state["studio_language"] = data["language"]
                if isinstance(data.get("footage_only"),bool):
                    st.session_state["studio_footage_only"] = data["footage_only"]
                st.session_state.update(studio_resume=(folder,"Recovered render"),studio_draft_script=script,
                    studio_draft_topic=script.title,studio_draft_profile=data.get("profile") if data.get("profile") in
                    ("long","short","reels") else script.format)
                st.rerun()
        except (ValueError,TypeError,OSError,KeyError):
            st.warning("অসমাপ্ত রেন্ডারের স্ক্রিপ্ট পড়া যায়নি।")


def quality(cfg,title,scenes,profile):
    info = preflight(scenes,profile)
    st.markdown("#### Script quality")
    st.caption(f"{info['words']} শব্দ · আনুমানিক {info['seconds']} সেকেন্ড · প্রতি মিনিটে ১৪০ শব্দ ধরে")
    for note in info["notes"]:
        st.warning(note)
    if st.button("Gemini দিয়ে স্ক্রিপ্ট ও দৃশ্য যাচাই",disabled=not cfg.gemini_api_key,
                 help="শিরোনাম ও দৃশ্যগুলো Gemini-তে যাবে।"):
        from ui.skill_studio import brain
        try:
            result = review(brain(cfg),title,scenes)
            st.metric("AI review",f"{result.score}/100")
            st.text(result.hook)
            for item in result.changes:
                st.text(item)
            for item in result.claims_to_check:
                st.warning("উৎস যাচাই করুন · "+item)
        except Exception as exc:
            st.error("AI review পাওয়া যায়নি · "+type(exc).__name__)


def exports(cfg):
    with st.expander("Long video → Shorts / Reels"):
        videos = list_output_videos(cfg.output_dir)
        if not videos:
            st.caption("প্রথমে একটি ভিডিও রেন্ডার করুন বা output ফোল্ডারে MP4 রাখুন।")
        else:
            source = st.selectbox("মূল ভিডিও",videos,format_func=lambda p:str(p.relative_to(cfg.output_dir)))
            profile = st.radio("Export",["short","reels"],horizontal=True)
            a,b = st.columns(2)
            start = a.number_input("শুরু · সেকেন্ড",0.,86399.,step=.5)
            seconds = b.number_input("দৈর্ঘ্য · সেকেন্ড",1,60,30 if profile=="reels" else 45,key="length_"+profile)
            fit = st.checkbox("পুরো ফ্রেম রাখুন · বন্ধ করলে মাঝখান থেকে কাটবে",value=True)
            if st.button("৯:১৬ ক্লিপ তৈরি করুন"):
                try:
                    with st.spinner("1080 × 1920 · লোকাল এক্সপোর্ট ও যাচাই…"):
                        info = vertical(cfg,source,start,seconds,profile,fit)
                    st.video(str(cfg.output_dir/info["path"]))
                    st.caption(info["path"])
                    for issue in info["blockers"]:
                        st.error(issue)
                except (ValueError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
                    st.error(str(exc))
    with st.expander("Mac · H.264 encoder"):
        if st.button("VideoToolbox পরীক্ষা করুন"):
            hardware.cache_clear()
            if hardware(resolve_ffmpeg()):
                st.success("হার্ডওয়্যার এনকোডিং চালু আছে।")
            else:
                st.info("হার্ডওয়্যার পরীক্ষা পাস করেনি। CPU দিয়ে এক্সপোর্ট হবে।")


def ai_cover(cfg,path,thumbnail):
    from PIL import Image,ImageOps
    from modules.video_checks import digest
    library = VideoLibrary(cfg)
    info = library.details(Path(path).relative_to(cfg.output_dir).as_posix())
    if not info or digest(Path(path))!=info["sha"]:
        return
    sha = info["sha"]
    trial = library.trial(sha)
    if trial["impressions_a"] or trial["impressions_b"] or trial["selected"]=="B":
        st.caption("আগের A/B ফলাফল বা নির্বাচিত B অপরিবর্তিত রাখা হয়েছে।")
        return
    if st.button("A/B পরীক্ষায় B হিসেবে এই AI ছবি ব্যবহার করুন"):
        import io, uuid
        dest = library.cover(sha,"B")
        temp = dest.with_name(uuid.uuid4().hex+".tmp")
        with Image.open(io.BytesIO(thumbnail)) as img:
            size = (720,1280) if info["height"]>info["width"] else (1280,720)
            ImageOps.fit(img.convert("RGB"),size).save(temp,"JPEG",quality=90)
        temp.replace(dest)
        dest.with_suffix(".ai").write_text(digest(dest))
        st.success("Video Calendar-এ A ও B তুলনা করুন।")
