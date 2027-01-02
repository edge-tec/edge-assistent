import json
import os
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import numpy as np
from fastapi.testclient import TestClient
from tests.support import app
from config.settings import Settings
from modules import owner_voice as owner, access
from modules.assistant_state import AssistantState
from modules.voice_personal import suppress_noise


class PersonalVoiceTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Settings(db_path=Path(tmp.name)/"voice.db",dry_run=True)
        self.me = np.eye(1,256,dtype="f4")
        self.other = np.eye(1,256,k=1,dtype="f4")
        for ctx in [patch.dict(os.environ,EDGE_CLOUD_RUNTIME="1"),
                    patch.object(access,"session_scope",return_value="password_session"),
                    patch("api.voice_api._live_settings",return_value=self.cfg),
                    patch.object(access,"AUTH_PATH",Path(tmp.name)/"admin.db")]:
            ctx.start()
            self.addCleanup(ctx.stop)
        self.client=TestClient(app,headers={"Authorization":"Bearer session"})
        self.addCleanup(self.client.close)

    def enroll(self):
        with patch.object(owner,"embeddings",return_value=self.me):
            owner.enroll(self.cfg,[b"one",b"two"],"321678")

    def test_cloud_login_does_not_replace_speaker_check(self):
        with patch("api.voice_api._get_agent") as agent:
            url="/voice/chat_audio_stream"
            files={"audio":("voice.webm",b"voice")}
            self.assertEqual(self.client.post(url,files=files).status_code,403)
            self.enroll()
            with patch.object(owner,"embeddings",return_value=self.other):
                self.assertEqual(self.client.post(url,files=files).status_code,428)
                self.assertEqual(self.client.post(url,files=files,data={"owner_pin":"321678"}).status_code,403)
            agent.assert_not_called()

    def test_whisper_only_sends_text_after_owner_check(self):
        self.enroll()
        with patch.object(owner,"embeddings",return_value=self.me),patch("modules.local_voice.transcribe",return_value="সময় কত") as stt,patch("api.voice_api._get_agent") as agent:
            agent.return_value.stream_turn.return_value=iter([])
            response=self.client.post("/voice/chat_audio_stream",files={"audio":("sample.webm",b"private")},
                data={"owner_pin":"321678","recognition":"local","clean_noise":"true"})
            self.assertEqual(response.status_code,200)
            stt.assert_called_once_with(b"private",clean=True,max_seconds=20)
            args=agent.return_value.stream_turn.call_args.kwargs
            self.assertNotIn("audio_bytes",args)
            self.assertEqual(args["transcript"],"সময় কত")
            stt.side_effect=RuntimeError("not installed")
            response=self.client.post("/voice/chat_audio_stream",files={"audio":("sample.webm",b"private")},
                data={"owner_pin":"321678","recognition":"local"})
            self.assertEqual(response.status_code,503)
            agent.assert_called_once()

    def test_proof_cannot_be_the_command(self):
        self.enroll()
        with patch.object(owner,"embeddings",return_value=self.me),patch("modules.speaker_encoder.decode",return_value=self.me),patch("modules.local_voice.transcribe") as stt:
            with self.assertRaises(owner.Challenge) as challenge:
                owner.verify_turn(self.cfg,b"same")
            stt.return_value=str(challenge.exception)
            with self.assertRaises(owner.OwnerRequired):
                owner.verify_turn(self.cfg,b"same",proof=b"same")
            stt.assert_not_called()

    def test_transitional_speaker_windows(self):
        mixed = owner.unit(self.me+self.other)
        self.assertTrue(owner.speaker_change(np.vstack([self.me,self.me,mixed,mixed,self.other,self.other])))
        self.assertFalse(owner.speaker_change(np.vstack([self.me]*8)))

    def test_noise_reduction(self):
        t=np.arange(32000)/16000
        clean=np.where((t>.5)&(t<1.5),.15*np.sin(2*np.pi*440*t),0)
        x=clean+.05*np.sin(2*np.pi*50*t)+np.random.default_rng(3).normal(0,.01,len(t))
        y=suppress_noise(x)
        self.assertEqual(len(x),len(y))
        self.assertTrue(np.isfinite(y).all())
        self.assertLess(np.std(y[:6000]),np.std(x[:6000])*.5)
        self.assertGreater(np.corrcoef(y[9000:22000],clean[9000:22000])[0,1],.95)

    def test_speech_dictionary_is_local_and_reversible(self):
        state=AssistantState(self.cfg.db_path)
        state.save_pronunciations("Edge = এজ\nEdge AI = এজ এআই\nএজ = দ্বিতীয়")
        self.assertEqual(state.spoken("Edge AI, Edge Edgebox"),"এজ এআই, এজ Edgebox")
        self.assertFalse(state.vocabulary())
        state.save_pronunciations("")
        self.assertEqual(state.spoken("Edge"),"Edge")

    def test_cloud_websocket_cannot_skip_check_with_admin_login(self):
        with patch("modules.gemini_live.BanglaVoiceAgent") as agent:
            with self.client.websocket_connect("/voice/live/ws") as ws:
                self.assertEqual(ws.receive_json(),{"type":"speaker_guard"})
            agent.assert_not_called()

    def test_segment_labels_and_bangla_dialogue(self):
        from modules.bangla_dialogue import local_reply
        self.enroll()
        rows=owner.speaker_segments(self.cfg,np.vstack([self.me,self.me,self.other]))
        self.assertEqual([r["কণ্ঠ"] for r in rows],["মালিকের সঙ্গে মিল","অপরিচিত"])
        self.assertTrue(local_reply(None,"এই এজ",[]))
        self.assertTrue(local_reply(None,"ভালো আছি",[{"assistant":"কেমন আছেন?"}]))

    def test_forced_offline_never_returns_audio(self):
        from modules.voice_personal import prepare_turn
        with patch.dict(os.environ,STT_PROVIDER="local"),patch("modules.local_voice.transcribe",return_value="বাংলা"):
            self.assertEqual(prepare_turn(b"secret","audio/wav","auto",True),{"transcript":"বাংলা"})
