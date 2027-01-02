"""No real microphone, remote model or live API is used."""
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import numpy as np
from fastapi.testclient import TestClient
from tests.support import app
from config.settings import Settings
from modules import owner_voice as owner
from modules.speaker_encoder import UnclearVoice, embeddings


class OwnerTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg=Settings(db_path=Path(tmp.name)/"edge.db",dry_run=True,gemini_api_key="")
        self.me = np.eye(1,256,dtype="f4")
        self.guest = np.eye(1,256,k=1,dtype="f4")
        self.pin="613840"
        for mock in [patch("modules.access.local_request",return_value=True),
                     patch("api.voice_api._live_settings",return_value=self.cfg),
                     patch("modules.gemini_live.verify_ws_auth",return_value=True)]:
            mock.start()
            self.addCleanup(mock.stop)
        self.client=TestClient(app)
        self.addCleanup(self.client.close)

    def setup_guard(self,strict=False):
        with patch.object(owner,"embeddings",return_value=self.me):
            owner.enroll(self.cfg,[b"private voice one",b"private voice two"],self.pin,strict)

    def test_profile_drift_guard(self):
        self.setup_guard()
        with patch.object(owner, "embeddings", return_value=self.me):
            owner.learn(self.cfg, b"new", self.pin)
            self.assertTrue(owner.match_report(self.cfg, b"owner")["matched"])
            with sqlite3.connect(owner._path(self.cfg)) as db:
                db.execute("UPDATE baseline SET center=?", (self.guest.tobytes(),))
            self.assertFalse(owner.matches(self.cfg, b"other"))

    def test_recall_older_bangla_facts(self):
        from modules.memory_store import AssistantMemoryStore
        store = AssistantMemoryStore(self.cfg.db_path)
        store.remember("personal", "ঠিকানা", "মিরপুর")
        store.remember("personal", "রং", "নীল")
        self.assertIn("মিরপুর", store.render_for_prompt(limit=1, query="আমার ঠিকানা কী?"))
        self.assertEqual(store.search("unrelated"), [])

    def test_one_time_spoken_challenge(self):
        from modules.local_voice import digits
        self.assertEqual(digits("এক দুই ৩ চার পাঁচ।"),"12345")
        self.setup_guard()
        with patch.object(owner,"embeddings",return_value=self.me), \
             patch("modules.speaker_encoder.decode",return_value=np.ones(5)), \
             patch("modules.local_voice.transcribe") as stt:
            with self.assertRaises(owner.Challenge) as challenge:
                owner.verify_turn(self.cfg,b"request")
            stt.return_value = str(challenge.exception)
            owner.verify_turn(self.cfg,b"request",proof=b"spoken")
            with self.assertRaises(owner.OwnerRequired):
                owner.verify_turn(self.cfg,b"request",proof=b"spoken")
            stt.assert_called_once()

    def test_learn_and_reject_speaker_change(self):
        self.setup_guard()
        self.assertTrue(owner.speaker_change(np.vstack([self.me]*3+[self.guest]*3)))
        with patch.object(owner,"embeddings",return_value=self.guest), self.assertRaises(UnclearVoice):
            owner.learn(self.cfg,b"guest",self.pin)
        with patch.object(owner,"embeddings",return_value=owner.unit(self.me+.15*self.guest)):
            owner.learn(self.cfg,b"mine",self.pin)
        import sqlite3
        with sqlite3.connect(owner._path(self.cfg)) as db:
            center = np.frombuffer(db.execute("SELECT center FROM owner").fetchone()[0],"<f4")
            self.assertTrue(0 < center[1] < .05)
        db.close()

    def test_scoped_guest(self):
        from modules.local_voice import guest_answer
        self.assertIn("এখন",guest_answer("এখন সময় কত?"))
        self.assertIn("বুঝতে পারিনি",guest_answer("এখন সময় কত আর আমার হিসাব দেখাও"))

    def test_guest_route_never_calls_agent(self):
        with patch("modules.local_voice.transcribe",return_value="মেসেজ পাঠাও"), patch("api.voice_api._get_agent") as agent:
            reply = self.client.post("/voice/guest",files={"audio":("voice.wav",b"guest")})
            self.assertIn("বুঝতে পারিনি",reply.json()["reply"])
            agent.assert_not_called()

    def test_protected_approval_and_delete(self):
        from modules.assistant_state import AssistantState
        from modules.memory_store import AssistantMemoryStore
        self.setup_guard()
        headers = {"X-Owner-PIN":self.pin}
        store = AssistantMemoryStore(self.cfg.db_path)
        fact = store.remember("business","shop","Studio")
        path = "/voice/memory/"+str(fact["id"])
        self.assertEqual(self.client.delete(path).status_code,403)
        self.assertEqual(self.client.delete(path,headers=headers).status_code,200)
        state = AssistantState(self.cfg.db_path)
        item = state.propose("whatsapp",{"to_phone":"123","text":"test"})
        url = "/voice/approvals/"+item["id"]
        with patch("api.assistant_controls.live_settings",return_value=self.cfg), \
             patch("modules.multi_publisher.MultiPlatformEngine.send_whatsapp_message",return_value={"status":"dry_run"}) as send:
            self.assertEqual(self.client.post(url,json={"approve":True}).status_code,403)
            send.assert_not_called()
            self.assertEqual(self.client.post(url,json={"approve":True},headers=headers).status_code,200)
            self.assertEqual(self.client.post(url,json={"approve":True},headers=headers).status_code,409)
            send.assert_called_once()

    def test_profile_privacy_and_remove(self):
        self.assertFalse(owner.enabled(self.cfg))
        self.setup_guard()
        path=owner._path(self.cfg)
        self.assertNotIn(b"private voice",path.read_bytes())
        self.assertNotIn(self.pin.encode(),path.read_bytes())
        with self.assertRaises(owner.OwnerRequired):
            owner.confirm(self.cfg,"123456",remove=True)
        with self.assertRaises(ValueError):
            self.setup_guard()
        owner.confirm(self.cfg,self.pin,remove=True)
        self.assertFalse(owner.enabled(self.cfg))

    def test_different_enrollment_samples(self):
        with patch.object(owner,"embeddings",side_effect=[self.me,self.guest]):
            with self.assertRaises(UnclearVoice):
                owner.enroll(self.cfg,[b"a",b"b"],self.pin)
        self.assertFalse(owner.enabled(self.cfg))

    def test_guest_permission_once_and_mixed_audio(self):
        self.setup_guard()
        with patch.object(owner,"embeddings",return_value=self.me):
            owner.authorize(self.cfg,b"mine")
        with patch.object(owner,"embeddings",return_value=np.vstack([self.me]*10+[self.guest])):
            with self.assertRaises(owner.OwnerRequired):
                owner.authorize(self.cfg,b"mixed")
            owner.authorize(self.cfg,b"mixed",self.pin)
            with self.assertRaises(owner.OwnerRequired):
                owner.authorize(self.cfg,b"mixed")

    def test_strict_and_lockout(self):
        self.setup_guard(True)
        with patch.object(owner,"embeddings",return_value=self.me):
            with self.assertRaises(owner.OwnerRequired):
                owner.authorize(self.cfg,b"mine")
        for _ in range(5):
            with self.assertRaises(owner.OwnerRequired):
                owner.confirm(self.cfg,"000000")
        with self.assertRaises(owner.OwnerRequired):
            owner.confirm(self.cfg,self.pin)

    def test_both_audio_paths_block_before_agent(self):
        self.setup_guard()
        with patch.object(owner,"embeddings",return_value=self.guest),patch("api.voice_api._get_agent") as agent:
            for path in ["/voice/chat_audio_stream","/voice/chat"]:
                files={"audio":("sample.wav",b"guest","audio/wav")}
                self.assertEqual(self.client.post(path,files=files).status_code,428)
                self.assertEqual(self.client.post(path,files=files,data={"owner_pin":"123456"}).status_code,403)
            agent.assert_not_called()
            agent.return_value.stream_turn.return_value=iter([])
            self.assertEqual(self.client.post("/voice/chat_audio_stream",files=files,
                                              data={"owner_pin":self.pin}).status_code,200)
            self.assertEqual(self.client.post("/voice/chat_audio_stream",files=files).status_code,428)
            agent.assert_called_once()

    def test_direct_websocket_guard(self):
        self.setup_guard()
        with self.client.websocket_connect("/voice/live/ws") as ws:
            self.assertEqual(ws.receive_json(),{"type":"speaker_guard"})

    def test_silence_and_constant_noise(self):
        for samples in (np.zeros(64000), np.random.default_rng(7).normal(0,.08,64000)):
            with patch("modules.speaker_encoder.decode",return_value=samples):
                with self.assertRaises(UnclearVoice):
                    embeddings(b"sample")

    def test_corrupt_profile_fails_closed(self):
        owner._path(self.cfg).write_bytes(b"bad")
        self.assertTrue(owner.enabled(self.cfg))
        with patch("api.voice_api._get_agent") as agent, self.assertLogs("api.voice_api",level="ERROR"):
            res=self.client.post("/voice/chat",files={"audio":("test.wav",b"a")})
            self.assertEqual(res.status_code,503)
            agent.assert_not_called()

    def test_preview_uses_selected_clone(self):
        from modules.integration_health import IntegrationHealthEngine
        from types import SimpleNamespace
        path = self.cfg.db_path.parent/"preview.wav"
        path.write_bytes(b"x"*700)
        profile = SimpleNamespace(name="বাংলা",voice_id="my-id")
        engine = IntegrationHealthEngine(self.cfg)
        with patch("src.voice_cloner.VoiceCloneManager.list_profiles",return_value=[profile]), \
             patch("src.voiceover.VoiceoverGenerator") as factory, \
             patch("modules.voice_agent.EdgeBanglaTTS.synthesize") as fallback:
            factory.return_value.synthesize.return_value = (path,1.2)
            self.assertEqual(engine._probe_tts_voice()["status"],"unverified")
            result = engine.preview_bangla_voice("আমি বাংলায় বলছি",cloned_profile_name="বাংলা")
            self.assertEqual(factory.call_args.kwargs["cloned_voice_id"],"my-id")
            self.assertFalse(result["fallback_used"])
            fallback.assert_not_called()

    def test_read_dashboard_never_initiates_live_checks(self):
        from modules.integration_health import IntegrationHealthEngine
        engine = IntegrationHealthEngine(self.cfg)
        with patch.object(engine,"test_all_apis") as test:
            self.assertEqual(engine.get_saved_snapshots()["connected"],0)
            test.assert_not_called()

    def test_change_mode_and_revoke_pending_proof(self):
        self.setup_guard()
        with patch.object(owner,"embeddings",return_value=self.me), \
             patch("modules.speaker_encoder.decode",return_value=np.ones(5)), \
             patch("modules.local_voice.transcribe") as stt:
            with self.assertRaises(owner.Challenge):
                owner.verify_turn(self.cfg,b"request")
            with self.assertRaises(owner.OwnerRequired):
                owner.confirm(self.cfg,"000000",strict=True)
            self.assertFalse(owner.profile_status(self.cfg)["strict"])
            owner.confirm(self.cfg,self.pin,strict=True)
            self.assertTrue(owner.profile_status(self.cfg)["strict"])
            with self.assertRaises(owner.OwnerRequired):
                owner.verify_turn(self.cfg,b"request")
            owner.confirm(self.cfg,self.pin,strict=False)
            with self.assertRaises(owner.OwnerRequired):
                owner.verify_turn(self.cfg,b"request",proof=b"stale")
            stt.assert_not_called()

    def test_reset_learning_without_resetting_pin(self):
        import sqlite3
        from contextlib import closing
        self.setup_guard(True)
        with patch.object(owner,"embeddings",return_value=owner.unit(self.me+.15*self.guest)):
            owner.learn(self.cfg,b"updated",self.pin)
        with self.assertRaises(owner.OwnerRequired):
            owner.confirm(self.cfg,"000000",restore=True)
        self.assertTrue(owner.profile_status(self.cfg)["learned"])
        owner.confirm(self.cfg,self.pin,restore=True)
        self.assertEqual(owner.profile_status(self.cfg),dict(strict=True,locked=False,learned=False))
        with closing(sqlite3.connect(owner._path(self.cfg))) as db:
            self.assertEqual(db.execute("SELECT center FROM owner").fetchone()[0],self.me.tobytes())

    def test_private_local_report(self):
        from modules.local_voice import owner_briefing
        from modules.voice_tools import VoiceToolRegistry
        VoiceToolRegistry(self.cfg)
        self.setup_guard()
        with patch("modules.local_voice.transcribe",return_value="আজকের হিসাব ও বুকিং বলো।") as stt:
            with patch.object(owner,"embeddings",return_value=self.guest),self.assertRaises(owner.OwnerRequired):
                owner_briefing(self.cfg,b"guest",self.pin)
            with patch.object(owner,"embeddings",return_value=self.me):
                with self.assertRaises(owner.OwnerRequired):
                    owner_briefing(self.cfg,b"mine","000000")
                stt.assert_not_called()
                _,answer=owner_briefing(self.cfg,b"mine",self.pin)
                self.assertIn("বুকিং",answer)
                self.assertIn("আয়",answer)
                stt.return_value="আজকের হিসাব আর ফেসবুকে পোস্ট করো"
                self.assertIn("কোনো কাজ করা হয়নি",owner_briefing(self.cfg,b"mine",self.pin)[1])

    def test_selected_report_still_requires_both_factors(self):
        from modules.local_voice import owner_briefing, REPORT_CHOICES
        from modules.voice_tools import VoiceToolRegistry
        VoiceToolRegistry(self.cfg)
        self.setup_guard()
        with patch("modules.local_voice.transcribe") as stt:
            with patch.object(owner,"embeddings",return_value=self.guest),self.assertRaises(owner.OwnerRequired):
                owner_briefing(self.cfg,b"guest",self.pin,"বুকিং")
            with patch.object(owner,"embeddings",return_value=self.me):
                with self.assertRaises(owner.OwnerRequired):
                    owner_briefing(self.cfg,b"mine","000000","বুকিং")
                for name in REPORT_CHOICES:
                    label,reply=owner_briefing(self.cfg,b"mine",self.pin,name)
                    self.assertEqual(label,name)
                    self.assertNotIn("কোনো কাজ করা হয়নি",reply)
                stt.assert_not_called()

    def test_owner_control_form(self):
        from streamlit.testing.v1 import AppTest
        self.setup_guard()
        app_ui=AppTest.from_string("""
import streamlit as st
from ui.owner_voice import _owner_controls
_owner_controls(st.session_state.cfg)
""")
        app_ui.session_state["cfg"]=self.cfg
        app_ui.run()
        self.assertFalse(app_ui.exception)
        app_ui.text_input[0].set_value(self.pin)
        app_ui.button[0].click().run()
        self.assertFalse(app_ui.exception)
        self.assertTrue(owner.profile_status(self.cfg)["strict"])

    def test_shortcuts_require_voice_pin_and_distinct_match(self):
        from modules.local_voice import teach_report,owner_briefing
        from modules.voice_tools import VoiceToolRegistry
        from modules.voice_shortcuts import recognize
        VoiceToolRegistry(self.cfg)
        self.setup_guard()
        ref=np.eye(40,dtype="f4")
        with patch("modules.voice_shortcuts.features",return_value=ref) as extract, \
             patch("modules.local_voice.transcribe") as stt:
            with patch.object(owner,"embeddings",return_value=self.guest),self.assertRaises(owner.OwnerRequired):
                teach_report(self.cfg,b"guest",self.pin,"হিসাব")
            with patch.object(owner,"embeddings",return_value=self.me):
                with self.assertRaises(owner.OwnerRequired):
                    teach_report(self.cfg,b"mine","000000","হিসাব")
                extract.assert_not_called()
                refs={"হিসাব":teach_report(self.cfg,b"mine",self.pin,"হিসাব")}
                with self.assertRaises(owner.OwnerRequired):
                    owner_briefing(self.cfg,b"mine","000000",shortcuts=refs)
                extract.return_value=np.insert(ref,10,ref[10],axis=0)
                label,reply=owner_briefing(self.cfg,b"mine",self.pin,shortcuts=refs)
                self.assertEqual(label,"হিসাব")
                self.assertIn("আয়",reply)
                with self.assertRaises(UnclearVoice):
                    recognize(b"x",dict(refs,other=ref))
                extract.return_value=ref[::-1]
                with self.assertRaises(UnclearVoice):
                    owner_briefing(self.cfg,b"mine",self.pin,shortcuts=refs)
                stt.assert_not_called()

    def test_speech_worker_reuse_and_restart(self):
        import sys,os
        from modules.local_voice import _SpeechWorker
        worker=_SpeechWorker()
        self.addCleanup(worker.stop)
        cmd=[sys.executable,"-I","-u","-c", """
import sys,json
while header:=sys.stdin.buffer.read(4):
    message=sys.stdin.buffer.read(int.from_bytes(header,'big')).decode()
    if message=='stop': break
    print(json.dumps(message),flush=True)
"""]
        self.assertEqual(worker.run(cmd,os.environ,b"test"),"test")
        first=worker.proc
        self.assertEqual(worker.run(cmd,os.environ,b"next"),"next")
        self.assertIs(worker.proc,first)
        with self.assertRaises(OSError):
            worker.run(cmd,os.environ,b"stop")
        self.assertIsNone(worker.proc)
        self.assertEqual(worker.run(cmd,os.environ,b"back"),"back")
        self.assertIsNot(worker.proc,first)

    def test_spoken_reports_and_extra_intent(self):
        from modules.daily_assistant import match_request
        for text in ("আজকের হিশাব বোলো","আয় ব্যয়ের রিপোর্ট","দয়া করে আজকের হিসেব দেখান"):
            self.assertEqual(match_request(text),("finance",))
        self.assertEqual(match_request("আজকের হিসাব ও বুকিং গুলো বলো।"),("finance","bookings"))
        self.assertFalse(match_request("আজকের হিসাব বলো না"))
        self.assertFalse(match_request("হিসাব ও বুকিং মুছে দাও"))

    def test_permanent_voice_shortcut_lifecycle(self):
        from modules.local_voice import teach_report,owner_briefing
        from modules.voice_shortcuts import saved_labels,forget_saved
        from modules.voice_tools import VoiceToolRegistry
        from dataclasses import replace
        VoiceToolRegistry(self.cfg)
        self.setup_guard()
        blob=b"private example recording"
        with patch.object(owner,"embeddings",return_value=self.me), \
             patch("modules.voice_shortcuts.features",return_value=np.eye(40,dtype="f4")), \
             patch("modules.local_voice.transcribe") as stt:
            teach_report(self.cfg,blob,self.pin,"বুকিং")
            self.assertEqual(saved_labels(self.cfg),[])
            with self.assertRaises(owner.OwnerRequired):
                teach_report(self.cfg,blob,"000000","বুকিং",persist=True)
            teach_report(self.cfg,blob,self.pin,"হিসাব",persist=True)
            fresh=replace(self.cfg)
            self.assertEqual(saved_labels(fresh),["হিসাব"])
            self.assertNotIn(blob,owner._path(fresh).read_bytes())
            self.assertEqual(owner_briefing(fresh,blob,self.pin,use_saved=True)[0],"হিসাব")
            with self.assertRaises(owner.OwnerRequired):
                forget_saved(fresh,"000000","হিসাব")
            forget_saved(fresh,self.pin,"হিসাব")
            self.assertEqual(saved_labels(self.cfg),[])
            with self.assertRaises(UnclearVoice):
                owner_briefing(fresh,blob,self.pin,use_saved=True)
            stt.assert_not_called()
            teach_report(self.cfg,blob,self.pin,"হিসাব",persist=True)
            owner.confirm(self.cfg,self.pin,remove=True)
            self.setup_guard()
            self.assertEqual(saved_labels(self.cfg),[])

    def test_enrolled_owner_memory_write(self):
        self.setup_guard()
        item=dict(category="personal",fact_key="নাম",fact_value="আনিস")
        self.assertEqual(self.client.post("/voice/memory",json=item).status_code,428)
        self.assertEqual(self.client.post("/voice/memory",json=item,headers={"X-Owner-PIN":"000000"}).status_code,403)
        self.assertFalse(self.client.get("/voice/memory").json()["facts"])
        self.assertEqual(self.client.post("/voice/memory",json=item,headers={"X-Owner-PIN":self.pin}).status_code,200)
        from modules.assistant_state import AssistantState
        state=AssistantState(self.cfg.db_path)
        request=state.propose("memory",dict(item,fact_value="করিম"))
        with self.assertRaises(owner.OwnerRequired):
            state.decide(request["id"],True,self.cfg)
        state.decide(request["id"],True,self.cfg,self.pin)
