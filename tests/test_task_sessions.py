import json
import os
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient
from tests.support import app
from config.settings import Settings
from modules import access
from modules.voice_agent import BanglaVoiceAgent
from modules.operations import Ops


class TaskSessions(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.cfg = Settings(db_path=root/"test.db",dry_run=True,gemini_api_key="")
        for item in (patch.object(access,"AUTH_PATH",root/"login.db"),
                     patch.dict(os.environ,EDGE_DESKTOP_PROCESS="0",LOCAL_SKIP_AUTH="false"),
                     patch("api.voice_api._live_settings",return_value=self.cfg),
                     patch("api.assistant_controls.live_settings",return_value=self.cfg)):
            item.start()
            self.addCleanup(item.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.agent = BanglaVoiceAgent(self.cfg,cache_dir=root/"audio")

    def login(self, browser=False):
        entry = {"password":"temporary session test password"}
        access.enroll_password_only(entry["password"])
        headers = {"X-Edge-UI":"1"} if browser else {}
        response = self.client.post("/auth/login",json=entry,headers=headers)
        self.assertEqual(response.status_code,200)
        if not browser:
            headers["Authorization"]="Bearer "+response.json()["access_token"]
        self.client.headers.update(headers)

    def test_password_memory_stream_and_logout(self):
        url="/voice/chat_stream"
        body={"text":"মনে রাখো, আমার চ্যানেলের নাম EchoVerse।","speak":False,"session_id":"task-test"}
        self.assertEqual(self.client.post(url,json=body).status_code,401)
        self.login(browser=True)
        with patch("api.voice_api._get_agent",return_value=self.agent):
            reply=self.client.post(url,json=body)
        self.assertIn("সেভ করেছি",json.loads(reply.text.splitlines()[-1])["full_reply"])
        self.assertFalse(self.agent.tools.state.pending())
        self.assertFalse(access.task_session())
        self.client.post("/auth/logout",follow_redirects=False)
        self.assertEqual(self.client.post(url,json=body).status_code,401)

    def test_password_video_and_pin_free_context(self):
        self.login()
        def stream(**kwargs):
            result=self.agent.tools.trigger_video_generation("local job")
            yield {"type":"done","full_reply":result["status"],"actions":[]}
        with patch("api.voice_api._get_agent",return_value=self.agent),patch.object(self.agent,"stream_turn",stream):
            r=self.client.post("/voice/chat_stream",json={"text":"video","speak":False})
        self.assertEqual(json.loads(r.text)["full_reply"],"queued")
        self.assertEqual(len(Ops(self.cfg).jobs()),1)
        self.assertFalse(self.agent.tools.state.pending())
        with patch("modules.owner_voice.require_action") as pin:
            self.assertEqual(self.client.post("/voice/context",json={"clear":True,"remember":False}).status_code,200)
            pin.assert_not_called()

    def test_desktop_only(self):
        with patch.dict(os.environ,EDGE_DESKTOP_PROCESS="1",APP_HOST="127.0.0.1"):
            headers={"host":"127.0.0.1:8008","origin":"http://127.0.0.1:8501"}
            self.assertTrue(access.local_request("127.0.0.1",headers))
            for extra in [{"x-forwarded-for":"127.0.0.1"},{"origin":"http://localhost:3333"},
                          {"origin":"https://example.org"},{"host":"example.org"}]:
                self.assertFalse(access.local_request("127.0.0.1",headers|extra))
            self.assertFalse(access.local_request("192.0.2.1",headers))

    def test_sign_in_covers_audio_and_live_tools(self):
        self.login(browser=True)
        def stream(**kwargs):
            yield {"type":"done","full_reply":str(access.task_session()),"actions":[]}
        with patch("api.voice_api._get_agent",return_value=self.agent),patch.object(self.agent,"stream_turn",stream),patch(
                "modules.owner_voice.verify_turn") as verify:
            reply=self.client.post("/voice/chat_audio_stream",files={"audio":("test.webm",b"sample","audio/webm")})
            self.assertEqual(json.loads(reply.text)["full_reply"],"True")
            verify.assert_not_called()
        async def live(ws,settings,voice):
            await ws.accept()
            await ws.send_json({"verified":access.task_session()})
            await ws.close()
        with patch("modules.gemini_live._run_authenticated_live",live):
            with self.client.websocket_connect("/voice/live/ws") as ws:
                self.assertTrue(ws.receive_json()["verified"])
        self.assertFalse(access.task_session())
