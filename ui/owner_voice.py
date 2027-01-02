"""Enrollment runs on the dashboard host without sending samples to a provider."""
import os
import secrets
import time
import sqlite3
import requests
import streamlit as st
from modules import owner_voice
from modules.speaker_encoder import weights
from ui.clone_recorder import record_voice


def _owner_controls(cfg):
    status = owner_voice.profile_status(cfg)
    strict = status["strict"]
    st.write("বর্তমান মোড · " + ("প্রতিবার PIN" if strict else "কণ্ঠ ও পাঁচ অঙ্কের লাইভ যাচাই অথবা PIN"))
    if status["locked"]:
        st.warning("বারবার ভুল PIN দেওয়া হয়েছে। সাময়িকভাবে PIN যাচাই বন্ধ আছে।")
    with st.form("owner_policy",clear_on_submit=True):
        choices=["কণ্ঠ ও লাইভ যাচাই চালু করুন" if strict else "প্রতিবার PIN চালু করুন"]
        if status["learned"]:
            choices.append("শেখানো সব নমুনা বাদ দিয়ে মূল কণ্ঠে ফিরুন")
        choice=st.selectbox("সুরক্ষা পরিবর্তন",choices)
        pin=st.text_input("পরিবর্তনের জন্য মালিকের PIN",type="password",max_chars=12)
        if st.form_submit_button("পরিবর্তন নিশ্চিত করুন"):
            if choice==choices[0]:
                owner_voice.confirm(cfg,pin,strict=not strict)
            else:
                owner_voice.confirm(cfg,pin,restore=True)
            st.rerun()
    from modules.local_voice import REPORT_CHOICES, owner_briefing, teach_report
    from modules.voice_shortcuts import saved_labels, forget_saved
    shortcuts=st.session_state.setdefault("report_shortcuts",{})
    saved=saved_labels(cfg)
    with st.form("teach_report",clear_on_submit=True):
        st.markdown("**নিজের বাক্যে রিপোর্ট খুলুন**")
        st.caption("২–৫ সেকেন্ডের বাক্য বলুন, যেমন ‘আমার আজকের দৈনিক রিপোর্ট দেখাও’। প্রতি রিপোর্টে আলাদা বাক্য বলুন। একই জায়গায় আবার শেখালে আগের বাক্য বদলে যাবে।")
        label=st.selectbox("কোন রিপোর্ট শেখাবেন",REPORT_CHOICES)
        sample=st.audio_input("একটি আলাদা বাক্য রেকর্ড করুন",key="shortcut_sample")
        teach_pin=st.text_input("বাক্য শেখানোর PIN",type="password",max_chars=12)
        persist=st.checkbox("পরের সেশনেও ব্যবহার করতে কণ্ঠের প্রোফাইলে বাক্যটির শব্দের বৈশিষ্ট্য সেভ করুন।")
        st.caption("টিক না দিলে শুধু এই সেশনে থাকবে। মূল অডিও সেভ হবে না।")
        if st.form_submit_button("বাক্য শেখান"):
            if sample is None:
                st.warning("আগে বাক্যটি রেকর্ড করুন।")
            else:
                ref=teach_report(cfg,sample.getvalue(),teach_pin,label,persist=persist)
                if persist:
                    shortcuts.pop(label,None)
                    saved=saved_labels(cfg)
                    st.success("কণ্ঠের প্রোফাইলে সেভ হয়েছে।")
                else:
                    shortcuts[label]=ref
                    st.success("এই সেশনের জন্য শেখানো হয়েছে।")
    if saved:
        st.caption("স্থায়ী বাক্য · "+", ".join(saved))
        with st.form("forget_voice_shortcut",clear_on_submit=True):
            delete_label=st.selectbox("যে স্থায়ী বাক্যটি সরাবেন",saved)
            delete_pin=st.text_input("বাক্য মুছতে মালিকের PIN",type="password",max_chars=12)
            if st.form_submit_button("নির্বাচিত স্থায়ী বাক্য মুছুন"):
                forget_saved(cfg,delete_pin,delete_label)
                st.rerun()
    if shortcuts:
        st.caption("এই সেশনের রিপোর্ট · "+", ".join(shortcuts))
        if st.button("এই সেশনের বাক্যগুলো সরান"):
            shortcuts.clear()
            st.rerun()
    shortcut_mode="এই সেশনের বাক্য"
    saved_mode="স্থায়ী বাক্য"
    with st.form("owner_briefing",clear_on_submit=True):
        st.markdown("**অফলাইন ব্যক্তিগত রিপোর্ট**")
        st.caption("কণ্ঠ ও PIN দুটোই লাগবে। ১–১০ সেকেন্ডে বলুন ‘এখন কী করব’, ‘আগামীকালের বুকিং দেখাও’ বা ‘দৈনিক রিপোর্ট’। অ্যাপের কম্পিউটারেই উত্তর তৈরি হবে।")
        choice=st.selectbox("রিপোর্টের ধরন",["প্রশ্ন শুনে বুঝুন",*([saved_mode] if saved else []),*([shortcut_mode] if shortcuts else []),*REPORT_CHOICES])
        st.caption("কথা ভুল শুনলে তালিকা থেকে সরাসরি রিপোর্ট বেছে নিন। তখন রেকর্ডিং শুধু কণ্ঠ যাচাইয়ে ব্যবহার হবে।")
        audio=st.audio_input("রিপোর্টের প্রশ্ন",key="private_brief_audio")
        report_pin=st.text_input("রিপোর্টের জন্য মালিকের PIN",type="password",max_chars=12)
        submit=st.form_submit_button("রিপোর্ট দেখুন")
    if submit:
        if audio is None:
            st.warning("প্রথমে প্রশ্নটি রেকর্ড করুন।")
        else:
            with st.spinner("কণ্ঠ ও প্রশ্ন যাচাই করছি…"):
                text,answer=owner_briefing(cfg,audio.getvalue(),report_pin,
                    choice if choice in REPORT_CHOICES else None,
                    shortcuts=shortcuts if choice==shortcut_mode else None,use_saved=choice==saved_mode)
            st.text(text)
            st.text(answer)


def _voice_diagnostics(cfg):
    from modules.local_voice import runtime,transcribe,digits
    from modules.voice_personal import cleaned_wav
    from modules.speaker_encoder import embeddings
    from modules.assistant_state import AssistantState

    try:
        runtime()
        whisper = True
    except RuntimeError:
        whisper = False
    try:
        weights()
        encoder = True
    except (OSError, RuntimeError):
        encoder = False
    owner_ok = owner_voice.ready(cfg)
    st.markdown("#### ব্যক্তিগত ভয়েস সহকারী")
    a,b,c = st.columns(3)
    a.metric("মালিকের প্রোফাইল","নিবন্ধিত" if owner_ok else "সেটআপ বাকি")
    b.metric("কণ্ঠ মডেল","যাচাইকৃত" if encoder else "পাওয়া যায়নি")
    c.metric("বাংলা Whisper","ফাইল আছে" if whisper else "সেটআপ বাকি")
    with st.expander("বাংলা শ্রুতিলিখন, শব্দ পরিষ্কার ও বক্তা পরীক্ষা"):
        st.caption("সার্ভারে এই পরীক্ষায় কোনো AI কমান্ড চলে না। ২–১৫ সেকেন্ড কথা বলুন। একজনের পরে আরেকজন বললে কণ্ঠ বদলের ইঙ্গিত পাওয়া যেতে পারে।")
        sample = st.audio_input("বাংলা পরীক্ষার রেকর্ডিং",key="voice_lab")
        if st.button("নমুনা পরীক্ষা করুন",disabled=not sample):
            blob = sample.getvalue()
            try:
                cleaned = cleaned_wav(blob)
                st.audio(cleaned,format="audio/wav")
                if encoder:
                    parts=embeddings(blob)
                    if owner_voice.speaker_change(parts):
                        st.warning("বক্তা বদলের সম্ভাবনা আছে। আলাদা করে বলুন।")
                    else:
                        st.caption(f"{len(parts)}টি অংশে স্পষ্ট বক্তা পরিবর্তন ধরা পড়েনি।")
                    if owner_ok:
                        st.table(owner_voice.speaker_segments(cfg,parts))
                        st.caption("অংশগুলো পরস্পর ওভারল্যাপ করে। এই অনুমান কোনো কাজের অনুমতি দেয় না।")
                if whisper:
                    with st.spinner("সার্ভারে বাংলা লেখা হচ্ছে…"):
                        st.text(transcribe(blob,max_seconds=20) or "কথা বোঝা যায়নি।")
            except (ValueError,RuntimeError) as exc:
                st.error(str(exc))
    if owner_ok:
        with st.expander("মালিকের কণ্ঠ ও লাইভ যাচাই পরীক্ষা"):
            st.caption("৫টি অঙ্ক ৯০ সেকেন্ডের মধ্যে বাংলায় আলাদা করে পড়ুন। ফল শুধু এই পরীক্ষার জন্য। এটি রেকর্ডিং বা নকল কণ্ঠ শনাক্ত করার নিশ্চয়তা দেয় না।")
            if st.button("নতুন অঙ্ক নিন",disabled=not whisper):
                st.session_state.voice_challenge=(str(10000+secrets.randbelow(90000)), time.time()+90, secrets.token_hex(5))
            challenge=st.session_state.get("voice_challenge")
            if challenge:
                code, expiry, nonce=challenge
                st.code("  ".join(code),language=None)
                proof=st.audio_input("অঙ্কগুলো পড়ুন",key="proof_"+nonce)
                if st.button("লাইভ নমুনা যাচাই",disabled=not proof):
                    del st.session_state["voice_challenge"]
                    try:
                        clip = proof.getvalue()
                        if expiry<=time.time():
                            st.warning("সময় শেষ। নতুন অঙ্ক নিন।")
                        elif owner_voice.matches(cfg,clip) and digits(transcribe(clip))==code:
                            st.success("কণ্ঠ ও অঙ্ক দুটোই মিলেছে।")
                        else:
                            st.error("কণ্ঠ বা অঙ্ক মেলেনি। নতুন করে চেষ্টা করুন।")
                    except (ValueError,RuntimeError,owner_voice.OwnerRequired) as exc:
                        st.error(str(exc))
    with st.expander("নিজের উচ্চারণ শেখান"):
        state = AssistantState(cfg.db_path)
        st.caption("শুধু সহকারীর কথায় উচ্চারণ বদলাবে। স্ক্রিনে লেখা ও কমান্ড ঠিক থাকবে। মুছতে লাইনটি বাদ দিয়ে সেভ করুন।")
        with st.form("speech_dictionary"):
            rules = st.text_area("শব্দ = উচ্চারণ",value="\n".join(f"{k} = {v}" for k,v in state.pronunciations().items()),
                                 placeholder="Edge = এজ\nToLet24 = টু লেট চব্বিশ",max_chars=6600)
            if st.form_submit_button("উচ্চারণ সেভ করুন"):
                try:
                    state.save_pronunciations(rules)
                    st.success("উচ্চারণ সংরক্ষিত হয়েছে।")
                except ValueError as exc:
                    st.error(str(exc))
        preview=st.text_input("উচ্চারণের লেখা পরীক্ষা করুন",key="say_as_preview")
        if preview:
            st.text(state.spoken(preview))


def render_owner(cfg):
    _voice_diagnostics(cfg)
    render_personal(cfg)
    on = owner_voice.enabled(cfg)
    if not on:
        st.session_state.pop("report_shortcuts",None)
    with st.expander("মালিকের কণ্ঠ নিবন্ধন · " + ("চালু" if on else "সেটআপ করুন"), icon=":material/record_voice_over:"):
        st.caption("ক্লাউডে ব্যক্তিগত ভয়েস কমান্ডের জন্য কণ্ঠের মিল এবং PIN বা পাঁচ অঙ্কের যাচাই প্রয়োজন।")
        st.warning("অতিথিকে ড্যাশবোর্ডের লগইন দেবেন না। অতিথির প্রশ্নের জন্য Voice settings থেকে অতিথি নির্বাচন করুন।")
        try:
            if on:
                _owner_controls(cfg)
                sample = record_voice("owner_test")
                if st.button("শুধু কণ্ঠের মিল পরীক্ষা",disabled=sample is None):
                    report = owner_voice.match_report(cfg, sample.getvalue())
                    st.caption(f"Similarity {report['similarity']:.3f} / 0.900 · "
                               f"Original {report['baseline']:.3f} / 0.860 · "
                               f"Mean {report['mean']:.3f} / {report['floor']:.3f} · "
                               f"Weakest {report['weakest']:.3f} / 0.800 · {report['windows']} windows")
                    if report["matched"]:
                        st.success("নিবন্ধিত কণ্ঠের সঙ্গে মিল পাওয়া গেছে।")
                    else:
                        st.info("যথেষ্ট মিল নেই। এই কণ্ঠে PIN লাগবে।")
                with st.form("learn_speaker",clear_on_submit=True):
                    st.caption("উপরের রেকর্ডারে নতুন ১০–৩০ সেকেন্ডের নমুনা দিন। মূল কণ্ঠের সঙ্গে মিললে প্রোফাইল আপডেট হবে।")
                    learn_pin = st.text_input("শেখানোর PIN",type="password",max_chars=12)
                    allow = st.checkbox("আমার এই নমুনা থেকে কণ্ঠের বৈশিষ্ট্য আপডেট করতে সম্মতি দিচ্ছি।")
                    if st.form_submit_button("নতুন নমুনা থেকে শিখুন",disabled=sample is None):
                        if not allow:
                            st.error("আগে সম্মতি দিন।")
                        else:
                            owner_voice.learn(cfg,sample.getvalue(),learn_pin)
                            st.success("কণ্ঠের প্রোফাইল আপডেট হয়েছে।")
                with st.form("remove_speaker",clear_on_submit=True):
                    st.caption("প্রোফাইল সরালে স্থায়ীভাবে শেখানো সব রিপোর্টের বাক্যও মুছে যাবে।")
                    pin = st.text_input("সুরক্ষা সরানোর PIN",type="password",max_chars=12)
                    if st.form_submit_button("প্রোফাইল মুছে সুরক্ষা বন্ধ করুন"):
                        owner_voice.confirm(cfg,pin,remove=True)
                        st.session_state.pop("report_shortcuts",None)
                        st.rerun()
                return
            weights()
            st.write("শান্ত জায়গায় আলাদা দুটি বাক্য বলুন। প্রতিটি ১০–৩০ সেকেন্ড।")
            st.caption("১ · আজকের কাজের পরিকল্পনা বাংলায় বলুন।")
            first = record_voice("owner_first")
            st.caption("২ · আপনার পরের ভিডিওর বিষয় ও গল্প বলুন।")
            second = record_voice("owner_second")
            with st.form("owner_setup", clear_on_submit=True):
                pin = st.text_input("মালিকের PIN · ৬–১২ অঙ্ক",type="password",max_chars=12)
                again = st.text_input("PIN আবার লিখুন",type="password",max_chars=12)
                strict = st.checkbox("মিল পেলেও প্রতিবার PIN চাই", value=True)
                st.caption("প্রতিবার PIN বন্ধ করলে মিল পাওয়া কণ্ঠে পাঁচটি এলোমেলো অঙ্ক পড়ে যাচাই করা যাবে।")
                consent = st.checkbox("এটি আমার কণ্ঠ। অ্যাপের সার্ভারে কণ্ঠের বৈশিষ্ট্য সংরক্ষণে সম্মতি দিচ্ছি।")
                if st.form_submit_button("কণ্ঠ সুরক্ষা চালু করুন",type="primary"):
                    if not consent or not first or not second or pin != again:
                        st.error("দুটি রেকর্ডিং, সম্মতি ও একই PIN প্রয়োজন।")
                        return
                    port = int(os.getenv("API_PORT","8008"))
                    info = requests.get(f"http://127.0.0.1:{port}/voice/health",timeout=3,allow_redirects=False)
                    if info.status_code != 200 or info.json().get("personal_voice") != 2:
                        st.error("নতুন Voice API চালু করে আবার চেষ্টা করুন।")
                        return
                    with st.spinner("কণ্ঠের মিল যাচাই হচ্ছে…"):
                        owner_voice.enroll(cfg,[first.getvalue(),second.getvalue()],pin,strict)
                    for key in ("owner_first_version","owner_second_version"):
                        st.session_state[key]=st.session_state.get(key,0)+1
                    st.rerun()
        except (owner_voice.OwnerRequired,ValueError,RuntimeError) as exc:
            st.error(str(exc))
        except requests.RequestException:
            st.error("Voice API পাওয়া যায়নি। হোস্টিংয়ে API সার্ভিস পরীক্ষা করুন।")
        except (sqlite3.Error,OSError):
            st.error("স্থানীয় কণ্ঠ প্রোফাইল পড়া বা সেভ করা যায়নি।")


def render_personal(cfg):
    from modules.assistant_state import AssistantState
    from modules.local_voice import guest_answer, transcribe
    with st.expander("অফলাইন বাংলা · অতিথির প্রশ্ন"):
        st.caption("শুধু সময়, তারিখ ও সাহায্য। অডিও অ্যাপের কম্পিউটারে প্রক্রিয়া হয়। হোস্টিং ব্যবহার করলে সার্ভারে সংযোগ লাগবে।")
        audio = st.audio_input("বলুন ‘এখন সময় কত’ বা ‘আজ কত তারিখ’",key="guest_question")
        if st.button("অতিথির প্রশ্ন শুনুন",disabled=audio is None):
            try:
                with st.spinner("বাংলা শুনছি…"):
                    text = transcribe(audio.getvalue())
                st.text(text)
                st.info(guest_answer(text))
            except (RuntimeError,ValueError) as exc:
                st.error(str(exc))
    with st.expander("ব্যক্তিগত মেমোরি অনুসন্ধান"):
        from modules.memory_store import AssistantMemoryStore
        query = st.text_input("নাম, পছন্দ বা বিষয় লিখুন", key="personal_search")
        if query.strip():
            facts = AssistantMemoryStore(cfg.db_path).search(query)
            if facts:
                st.dataframe(facts, hide_index=True)
            else:
                st.info("কোনো মিল পাওয়া যায়নি।")
    with st.expander("ব্যক্তিগত শব্দভান্ডার"):
        state = AssistantState(cfg.db_path)
        st.caption("প্রতি লাইনে একটি নাম বা আঞ্চলিক শব্দ লিখুন। সেভ করা শব্দ AI-এর অনলাইন নির্দেশনায় যাবে। গোপন তথ্য দেবেন না।")
        with st.form("personal_words"):
            text = st.text_area("শব্দ = অর্থ",value="\n".join(f"{k} = {v}" for k,v in state.vocabulary().items()),
                                placeholder="আমাগো দোকান = মিজান ফটো স্টুডিও",max_chars=6600)
            if st.form_submit_button("শব্দগুলো সেভ করুন"):
                try:
                    state.save_words(text)
                    st.success("শব্দভান্ডার আপডেট হয়েছে।")
                except ValueError as exc:
                    st.error(str(exc))
