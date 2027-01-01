"""Skill library, correction consent and video feedback controls."""
import hashlib
import json
import streamlit as st
from modules import skill_learning as learn
from modules.video_skills import catalog,combine,preference,unpack,toggle,Skill,save


def chooser(cfg,packs,default=False):
    initial = unpack(preference(cfg))
    options = ["","@auto"]+[k for k,p in packs.items() if not default or p.mode=="standard"]
    first = initial[0] if initial and initial[0] in options else ""
    label = "Default skill" if default else "Video skill"
    widget = "saved_skill" if default else "video_pack"
    if widget in st.session_state and st.session_state[widget] not in options:
        del st.session_state[widget]
    key = st.selectbox(label,options,index=options.index(first),key=widget,
        format_func=lambda k:"Auto · বিষয় অনুযায়ী" if k=="@auto" else packs[k].name if k else "Off")
    if not key or (key in packs and packs[key].mode!="standard"):
        return key
    available = [k for k,p in packs.items() if k!=key and p.mode=="standard"]
    extra = []
    if available:
        extra = st.multiselect("সহায়ক স্কিল · পছন্দের ক্রমে বাছুন",available,
            default=[k for k in initial[1:] if k in available] if key==first else [],
            max_selections=3,key=widget+"_extras_"+key,format_func=lambda k:packs[k].name)
    st.caption("প্রথম স্কিল কাঠামো ঠিক করবে। সহায়ক স্কিল ভাষা ও দৃশ্যের ধরন যোগ করবে। Auto একই স্কিল দুবার নেয় না।")
    return combine([key,*extra])


def marketplace(cfg,packs):
    path = cfg.db_path
    all_skills = catalog(path,include_disabled=True)
    with st.expander("Skill Marketplace · স্থানীয় সংগ্রহ"):
        st.caption("ইনস্টলের আগে নির্দেশনা দেখুন। প্যাকগুলো এই অ্যাপেই আছে। কোনো বাইরের কোড চলবে না।")
        search = st.text_input("নাম বা বিষয় খুঁজুন").strip().casefold()
        for slug,(name,tags,body) in learn.MARKET.items():
            if search not in (name+" "+tags+" "+body).casefold():
                continue
            key = "store-"+slug
            with st.container(border=True):
                st.write(name)
                st.caption(tags)
                st.text(body)
                if key in all_skills:
                    st.caption("সক্রিয়" if key in packs else "বন্ধ")
                elif st.button("ইনস্টল করুন",key="install_"+slug):
                    st.session_state.next_skill=learn.install(path,slug)
                    st.rerun()
        from modules.video_skills import BUILTINS
        personal = [k for k in all_skills if k not in BUILTINS]
        if personal:
            key=st.selectbox("ইনস্টল করা ও নিজের স্কিল",personal,format_func=lambda k:all_skills[k].name)
            st.caption("বন্ধ করলে পুরোনো সংস্করণ থাকবে। ডিফল্ট তালিকা থেকে স্কিলটি বাদ যাবে।")
            if st.button("স্কিল বন্ধ করুন" if key in packs else "আবার চালু করুন"):
                toggle(path,key,key not in packs)
                st.rerun()


def learn_edits(cfg,draft,title,desc,scenes,profile):
    changes = [("Title",draft.title,title),("Description",draft.description,desc)]
    for a,b in zip(draft.scenes,scenes):
        for field in ("narration","visual_query","fallback_query","art_direction"):
            changes.append((f"{a.scene_number} · {field}",getattr(a,field),getattr(b,field)))
    changes = [item for item in changes if item[1]!=item[2] and item[2].strip()]
    review_changes(cfg,profile,changes)


def review_changes(cfg,profile,changes):
    if not changes:
        return
    with st.expander("Learn from my corrections · সংশোধন শেখান"):
        st.caption("এটি ঐচ্ছিক। একই ফরম্যাটের পরবর্তী স্ক্রিপ্টে সর্বশেষ ৬টি অনুমোদিত উদাহরণ Gemini-তে যাবে। গোপন তথ্য রাখবেন না।")
        selected=[]
        for field,before,after in changes:
            if max(len(before),len(after))>2000:
                st.caption(f"{field} · ২০০০ অক্ষরের বেশি হওয়ায় বাদ দেওয়া হয়েছে।")
                continue
            a,b = st.columns(2)
            a.text(before)
            b.text(after)
            signature = hashlib.sha256(json.dumps([profile,field,before,after]).encode()).hexdigest()
            if st.checkbox(field,key="learn_"+signature):
                selected.append((field,before,after))
        if st.button("নির্বাচিত উদাহরণ সেভ ও ব্যবহারের অনুমতি দিন",disabled=not selected):
            try:
                learn.remember(cfg.db_path,profile,selected,consent=True)
                st.success("সেভ হয়েছে। Skill Studio থেকে সরাতে পারবেন।")
            except ValueError as exc:
                st.error(str(exc))


def learning_panel(cfg):
    with st.expander("সেভ করা সংশোধন ও ভিডিওর ফলাফল"):
        rows=learn.corrections(cfg.db_path)
        if rows:
            row=st.selectbox("অনুমোদিত উদাহরণ",rows,format_func=lambda r:f"#{r[0]} · {r[1]} · {r[2]}")
            st.text(row[3])
            st.text(row[4])
            if st.button("এই উদাহরণ ভুলে যান",key="forget_"+str(row[0])):
                learn.forget(cfg.db_path,row[0])
                st.rerun()
        else:
            st.caption("Video Studio বা 3D স্ক্রিপ্টের ড্রাফট সংশোধন করে উদাহরণ সেভ করুন।")
        st.caption("প্রতি আপলোডের সর্বশেষ নমুনা, অন্তত ১০ ভিউ। একই স্কিল ও সংস্করণে ৩টি আপলোড হলে পরের স্ক্রিপ্টে সেরা সূচনার ধরন বিবেচিত হবে।")
        for fmt in ("short","long"):
            items = learn.performance(cfg,fmt)
            st.write(fmt.title())
            if items:
                st.dataframe([{"Skill":r["label"],"Uploads":r["uploads"],"Views":r["views"],
                    "Retention %":r["retention"],"Best video":r["best"],"Peak %":r["peak"],"Best hook":r["hook"]} for r in items],hide_index=True)
            else:
                st.caption("স্কিলসহ প্রকাশিত ভিডিওর পর্যাপ্ত অ্যানালিটিক্স নেই।")


def local_reference(cfg):
    with st.expander("Reference video · লোকাল কাট ও আলো বিশ্লেষণ"):
        st.caption("নিজের বা অনুমোদিত MP4 দিন। প্রথম ১৮০ সেকেন্ডে প্রতি সেকেন্ডে ৫টি ফ্রেম দেখা হবে। ক্যামেরার নড়াচড়া কাট হিসেবে ধরা পড়তে পারে।")
        video = st.file_uploader("স্থানীয় বিশ্লেষণ · সর্বোচ্চ ১০০ MB",type=["mp4"],key="local_ref")
        if not video:
            return
        key = hashlib.sha256(video.getbuffer()).hexdigest()
        if st.button("Gemini ছাড়াই বিশ্লেষণ করুন"):
            st.session_state.ref_result=(key,learn.editing_profile(video.getvalue()))
        saved = st.session_state.get("ref_result")
        if saved and saved[0]==key:
            r=saved[1]
            st.write(f"{r['seconds']}s · {len(r['cuts'])} সম্ভাব্য কাট · মধ্যম শট {r['median']}s · {r['lighting']}")
            if r["cuts"]:
                st.caption(", ".join(map(str,r["cuts"]))+" s")
            name=st.text_input("নতুন স্টাইলের নাম",value=video.name.rsplit(".",1)[0],key="name_"+key)
            body=st.text_area("শেখানোর আগে নির্দেশনা দেখুন",value=r["rule"],key="rules_"+key)
            if st.button("এই স্টাইল স্কিল হিসেবে সেভ করুন"):
                import uuid
                pack = Skill(uuid.uuid4().hex,name,body,"standard")
                save(cfg.db_path,pack)
                st.session_state.next_skill=pack.key
                st.rerun()
