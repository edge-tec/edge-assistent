import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from tests.support import app
from config.settings import Settings
from modules import access
from modules.assistant_state import AssistantState
from modules.operations import Ops
from modules.voice_agent import BanglaVoiceAgent
from modules.voice_fallback import alternate


class AssistantTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.cfg = Settings(db_path=root/"voice.db",gemini_api_key="",dry_run=True,
                            voice_fallback_url="",voice_fallback_model="",voice_fallback_stt="")
        for change in [patch.object(access,"AUTH_PATH",root/"auth.db"),
                       patch("modules.executive_actions.DRAFTS_DIR",root/"drafts"),
                       patch("api.assistant_controls.live_settings",return_value=self.cfg),
                       patch("api.voice_api._live_settings",return_value=self.cfg),
                       patch("api.voice_api.VOICE_CACHE_DIR",root/"audio"),
                       patch("modules.meter.Ops",return_value=Ops(self.cfg))]:
            change.start()
            self.addCleanup(change.stop)
        with access.store() as db:
            token = access.issue(db,"admin",60)
        self.client = TestClient(app,headers={"Authorization":"Bearer "+token})
        self.addCleanup(self.client.close)
        self.agent = BanglaVoiceAgent(self.cfg,cache_dir=root/"audio")
        self.state = self.agent.tools.state

    def test_personal_style_survives_new_session(self):
        self.state.save_style("সম্বোধন ছাড়া","সংক্ষিপ্ত")
        self.assertEqual(AssistantState(self.cfg.db_path).style(),("সম্বোধন ছাড়া","সংক্ষিপ্ত"))
        self.assertIn("Do not use any title", self.agent.system_prompt())
        self.assertFalse(self.state.preferences()["remember"])
        with self.assertRaises(ValueError):
            self.state.save_style("other","সংক্ষিপ্ত")

    def test_local_daily_multi_request(self):
        from modules.daily_assistant import match_request
        self.assertFalse(match_request("হিসাব ও পোস্ট করে দাও"))
        self.assertEqual(match_request("ajker hisab ar booking dao"), ("finance","bookings"))
        self.agent.tools.weekly_report.add_entry("income","photo",1200)
        self.agent.tools.weekly_report.add_entry("expense","photo",150)
        with patch("modules.voice_agent.BanglaVoiceAgent._reason_fast") as reasoning, patch("modules.voice_agent.BanglaVoiceAgent._make_audio_chunk_event") as audio:
            payload = {"text":"আজকের হিসাব, বুকিং ও রিমাইন্ডার দেখাও","speak":False}
            resp = self.client.post("/voice/chat_stream",json=payload)
            events = [json.loads(line) for line in resp.text.splitlines()]
            self.assertEqual(events[-1]["provider"],"local")
            self.assertEqual(events[-1]["actions"],["daily_finance","daily_bookings","daily_reminders"])
            self.assertIn("1,050 টাকা", events[-1]["full_reply"])
            self.assertIsNone(self.client.post("/voice/chat_text",json=payload).json()["audio_base64"])
            audio.assert_not_called()
            reasoning.assert_not_called()

    def test_date_bounds_and_booking_alert(self):
        from datetime import datetime
        from modules.daily_assistant import daily_summary
        now = datetime(2027,1,1,9)
        with self.state.connect() as db:
            db.executemany("INSERT INTO client_bookings(client_name,service_type,event_datetime,due_amount) VALUES('Test','Photo',?,?)",
                [("2026-12-31 15:00",100)]*32 + [("2027-01-01 10:30",200),("2027-01-02 00:00",500)])
        with self.state.connect() as db:
            report = " ".join(daily_summary(db, now=now))
        self.assertIn("নিশ্চিত বুকিং 1টি",report)
        self.assertIn("200 টাকা",report)
        self.assertIn("10:30",report)
        with patch.dict("os.environ",MORNING_BRIEFING_HOUR="invalid"):
            self.agent.tools.proactive.run_cycle(now)
        self.assertTrue(any("10:30" in row["message"] and row["alert_type"]=="booking"
                            for row in self.agent.tools.proactive.list_alerts()))

    def test_briefing_without_gemini(self):
        with patch("modules.voice_agent.EdgeBanglaTTS.synthesize",side_effect=OSError()):
            result = self.agent.generate_daily_briefing()
        self.assertIn("local_briefing", result.actions_triggered)
        self.assertIn("রিমাইন্ডার",result.reply_text)
        self.assertIsNone(result.audio_path)

    def test_speech_notation(self):
        from modules.voice_agent import _spoken_bangla
        self.assertEqual(_spoken_bangla("৳1,200 15% 14:30 PDF"), "1200 টাকা 15 শতাংশ দুপুর 2টা 30 মিনিট পিডিএফ")

    def test_context_opt_in_and_clear(self):
        self.state.save_turn("private","answer",0)
        revision = self.state.configure(True)["revision"]
        self.assertFalse(self.state.recall("",[]))
        self.state.save_turn("ঢাকা","বৃষ্টি",revision)
        for n in range(5):
            self.state.save_turn("other",str(n),revision)
        restored = AssistantState(self.cfg.db_path)
        self.assertIn("বৃষ্টি",[r["assistant"] for r in restored.recall("ঢাকা",[])])
        self.client.post("/voice/context",json={"clear":True,"remember":True})
        self.state.save_turn("stale","deleted",revision)
        self.assertEqual(restored.recall("",[]),[])

    def test_video_once(self):
        request = self.agent.tools.trigger_video_generation("video")
        self.assertEqual(request["status"],"awaiting_approval")
        self.assertFalse(Ops(self.cfg).jobs())
        path = "/voice/approvals/"+request["id"]
        self.assertEqual(self.client.post(path,json={"approve":"yes"}).status_code,422)
        self.assertEqual(self.client.post(path,json={"approve":True}).json()["status"],"queued")
        self.assertEqual(self.client.post(path,json={"approve":True}).status_code,409)
        self.assertEqual(len(Ops(self.cfg).jobs()),1)

    def test_ledger_cancel_and_expiry(self):
        req = self.agent.tools.record_finance_entry("income",99)
        self.assertEqual(self.state.decide(req["id"],False,self.cfg)["status"],"cancelled")
        self.assertEqual(self.agent.tools.weekly_report.list_entries(),[])
        req = self.agent.tools.record_finance_entry("income",99)
        with patch("modules.assistant_state.time.time",return_value=time.time()+301):
            with self.assertRaises(ValueError):
                self.state.decide(req["id"],True,self.cfg)
        self.assertEqual(self.agent.tools.weekly_report.list_entries(),[])

    def test_stream_and_voice_selection(self):
        def generate_content_stream(**kwargs):
            for part in ["জি।","পরের ","উত্তর। শেষ।"]:
                yield SimpleNamespace(text=part)
        self.agent._client = SimpleNamespace(models=SimpleNamespace(generate_content_stream=generate_content_stream))
        with patch("modules.voice_agent.EdgeBanglaTTS.synthesize",side_effect=OSError()):
            events = list(self.agent.stream_turn(transcript="হ্যালো"))
        self.assertEqual(events[0]["type"],"text")
        self.assertEqual([e["index"] for e in events if e["type"]=="chunk"],[0,1,2])
        self.assertEqual(events[-1]["full_reply"],"জি। পরের উত্তর। শেষ।")

    def test_fallback_no_duplicate_actions(self):
        def generate_content_stream(**kwargs):
            self.agent.tools.record_finance_entry("income",5)
            raise TimeoutError()
            yield
        self.agent._client = SimpleNamespace(models=SimpleNamespace(generate_content_stream=generate_content_stream))
        with patch("modules.voice_agent.alternate") as backup, patch.object(self.agent,"_make_audio_chunk_event",return_value={}):
            result = list(self.agent.stream_turn(transcript="income"))
            backup.assert_not_called()
            self.assertEqual(result[-1]["provider"],"interrupted")
            self.assertEqual(len(self.state.pending()),1)

    def test_alternate_is_opt_in(self):
        with patch("modules.voice_fallback.requests.post") as post:
            self.assertIsNone(alternate(self.cfg,text="test"))
            self.cfg.voice_fallback_url="https://voice.invalid/v1"
            self.cfg.voice_fallback_model="test"
            self.assertIsNone(alternate(self.cfg,audio=b"audio"))
            post.assert_not_called()
            post.return_value.status_code=200
            post.return_value.json.return_value={"choices":[{"message":{"content":"উত্তর"}}]}
            self.assertEqual(alternate(self.cfg,text="প্রশ্ন"),("প্রশ্ন","উত্তর"))
            self.assertEqual(len(post.call_args.kwargs["json"]["messages"]),2)

    def test_api_fallback_stream(self):
        with patch("modules.voice_agent.alternate",return_value=("হ্যালো","জি বলুন।")), patch("modules.voice_agent.EdgeBanglaTTS.synthesize",side_effect=OSError()):
            response=self.client.post("/voice/chat_stream",json={"text":"হ্যালো","session_id":"test-assistant"})
            events=[json.loads(line) for line in response.text.splitlines()]
            self.assertEqual(events[-1]["provider"],"fallback")
            self.assertEqual(events[-1]["full_reply"],"জি বলুন।")

    def test_draft_search_and_missing_update(self):
        engine = self.agent.tools.exec_actions
        engine._save_deliverable("fb_post","Older","বাংলা")
        engine._save_deliverable("email","Newer","Text")
        self.assertEqual(engine.list_deliverables(limit=1, query="বাংলা")[0]["title"],"Older")
        self.assertEqual(self.client.put("/voice/actions/999",json={"title":"x","content":"y"}).status_code,404)

    def test_local_access_is_direct_only(self):
        with patch.dict("os.environ", LOCAL_SKIP_AUTH="true", APP_HOST="127.0.0.1"):
            headers = {"Host":"localhost:8008","Origin":"http://127.0.0.1:8501"}
            self.assertTrue(access.local_request("127.0.0.1",headers))
            for extra in [{"Host":"example.org"},{"X-Forwarded-Proto":"https"},{"Origin":"https://example.org"}]:
                self.assertFalse(access.local_request("127.0.0.1",headers | extra))

    def test_youtube_handoff(self):
        from modules import youtube_connect as yt
        import subprocess, sys
        path = self.cfg.db_path.parent/"client.json"
        yt.save_oauth_client_credentials("test.apps.googleusercontent.com","test",dest_path=path)
        self.cfg.youtube_client_secrets_file = path
        result = yt.build_web_oauth_url(self.cfg, label="Test")
        self.assertIn("code_challenge=",result["auth_url"])
        program = """from modules import access, youtube_connect as yt
from pathlib import Path
import sys
access.AUTH_PATH = Path(sys.argv[1])
meta = yt._oauth_state(sys.argv[2])
assert meta["label"] == "Test" and meta["code_verifier"]
"""
        subprocess.run([sys.executable,"-c",program,str(access.AUTH_PATH),result["state"]],check=True)
        self.assertIsNone(yt._oauth_state(result["state"]))
        yt._oauth_state("old", {"label":"old"})
        with patch("time.time",return_value=time.time()+601):
            self.assertIsNone(yt._oauth_state("old"))

    def test_single_alert_dispatch(self):
        from modules.proactive_engine import ProactiveEngine
        from concurrent.futures import ThreadPoolExecutor
        engine = ProactiveEngine(self.cfg)
        with patch.object(engine,"_send_telegram_note",return_value=True) as send, ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _:engine.create_alert("same","test","Title","Body"),range(4)))
            self.assertEqual(sum(bool(row) for row in results),1)
            send.assert_called_once()

    def test_draft_review_before_delivery(self):
        item = self.agent.tools.exec_actions._save_deliverable("fb_post","Title","Approved copy")
        for kind in ("publish_fb","telegram"):
            with patch("requests.post") as post:
                req = self.client.post(f"/voice/actions/{item['id']}/{kind}").json()
                self.assertEqual(req["status"],"awaiting_approval")
                card = self.client.get("/voice/approvals").json()["items"][0]
                self.assertEqual(card["payload"]["content"],"Approved copy")
                self.assertEqual(self.client.post("/voice/approvals/"+req["id"],json={"approve":True}).json()["status"],"dry_run")
                post.assert_not_called()

    def test_audio_fallback_with_explicit_transcription(self):
        self.cfg.voice_fallback_url="https://voice.invalid/v1"
        self.cfg.voice_fallback_model="chat"
        self.cfg.voice_fallback_stt="speech"
        with patch("modules.voice_fallback.requests.post") as post:
            post.return_value.status_code=200
            post.return_value.json.side_effect=[{"text":"কি খবর"},{"choices":[{"message":{"content":"ভালো"}}]}]
            self.assertEqual(alternate(self.cfg,audio=b"sample"),("কি খবর","ভালো"))
            self.assertEqual(post.call_count,2)

    def test_gemini_live_tools_and_ws_auth(self):
        from modules.gemini_live import build_live_tool_declarations, execute_live_tool, resolve_live_voice
        decls = build_live_tool_declarations(self.agent.tools)
        names = {d["name"] for d in decls}
        self.assertIn("search_live_web", names)
        self.assertIn("trigger_video_generation", names)
        self.assertIn("get_system_status", names)
        self.assertEqual(resolve_live_voice("gemini:Aoede"), "Aoede")
        self.assertEqual(resolve_live_voice("bn-BD-PradeepNeural"), "Charon")
        self.assertEqual(resolve_live_voice("bn-BD-NabanitaNeural"), "Fola")
        res, is_err = execute_live_tool(self.agent.tools, "get_system_status", {})
        self.assertFalse(is_err)
        self.assertIn("health", res)
        res_bad, is_err_bad = execute_live_tool(self.agent.tools, "nonexistent_tool", {})
        self.assertTrue(is_err_bad)
        self.assertIn("error", res_bad)
        token = self.client.headers["authorization"].split()[1]
        with self.client.websocket_connect("/voice/live/ws", headers={"Authorization":""},
                                           subprotocols=["edge-live","edge-auth."+token]) as ws:
            self.assertEqual(ws.accepted_subprotocol,"edge-live")
            self.assertEqual(ws.receive_json()["type"],"error")  # no API key in tests
        with TestClient(app) as unauth:
            with self.assertRaises(Exception):
                with unauth.websocket_connect("/voice/live/ws"):
                    pass

    def test_executive_automation_suite(self):
        with patch("modules.weekly_report.REPORTS_DIR", self.cfg.db_path.parent / "reports"):
            booked = self.agent.tools.book_client_appointment(
                client_name="রহিম সাহেব",
                service_type="ওয়েডিং ফটোগ্রাফি",
                event_datetime="2027-01-15 16:00",
                phone="01700000000",
                package_amount=35000,
                advance_paid=10000,
                location="ধানমন্ডি, ঢাকা",
            )
            self.assertEqual(booked["status"], "booked")
            self.assertEqual(booked["booking"]["due_amount"], 25000.0)
            self.assertTrue(booked["booking"]["ics_filename"].endswith(".ics"))
            ics_resp = self.client.get(booked["booking"]["calendar_download_url"])
            self.assertEqual(ics_resp.status_code, 200)
            self.assertIn("BEGIN:VCALENDAR", ics_resp.text)
            self.assertEqual(len(self.client.get("/bookings").json()["bookings"]), 1)

            inv = self.agent.tools.create_pdf_invoice_or_quotation(
                doc_type="invoice",
                client_name="রহিম সাহেব",
                items_summary="Bridal Portrait, Full Wedding Shoot, 40-page Album",
                total_amount_bdt=35000,
                advance_paid_bdt=10000,
            )
            self.assertEqual(inv["status"], "generated")
            self.assertEqual(inv["due_bdt"], 25000.0)
            pdf_resp = self.client.get(inv["download_url"])
            self.assertEqual(pdf_resp.status_code, 200)
            self.assertTrue(pdf_resp.content.startswith(b"%PDF"))

            wa = self.agent.tools.send_whatsapp_message("8801700000000", "আপনার বুকিং কনফার্ম হয়েছে।")
            self.assertEqual(wa["status"], "awaiting_approval")
            self.assertEqual(self.client.post("/voice/approvals/" + wa["id"], json={"approve": True}).json()["status"], "dry_run")

            with patch("modules.executive_actions.ExecutiveActionEngine._generate_bangla_copy", return_value="ঈদের সেরা ফটো স্টুডিও অফার!"):
                email_req = self.agent.tools.draft_or_send_email("client@example.com", "Wedding Quote", "Package details", send_now=True)
                self.assertEqual(email_req["status"], "awaiting_approval")
                self.assertEqual(self.client.post("/voice/approvals/" + email_req["approval"]["id"], json={"approve": True}).json()["status"], "dry_run")

                camp = self.agent.tools.launch_full_campaign("ঈদ স্পেশাল ফটো স্টুডিও অফার", "২০% ছাড়", "short", "2027-01-10 19:00")
                self.assertEqual(camp["status"], "campaign_prepared")
                self.assertEqual(camp["video_approval"]["status"], "awaiting_approval")

            status = self.client.get("/integrations/status").json()
            self.assertIn("connected", status)
            self.assertIn("missing", status)

    def test_rag_knowledge_and_proactive_alerts(self):
        added = self.client.post(
            "/knowledge",
            json={
                "title": "Wedding Price List 2027",
                "category": "price_list",
                "content": "Gold Wedding Package 35000 BDT includes bridal portrait, full coverage, and 40-page album. Platinum Package 60000 BDT includes cinema film.",
            },
        ).json()
        self.assertEqual(added["status"], "indexed")
        doc_id = added["document"]["id"]
        self.assertEqual(len(self.client.get("/knowledge").json()["documents"]), 1)

        hits = self.client.get("/knowledge/search?q=Platinum%20Package%2060000").json()["matches"]
        self.assertTrue(hits)
        self.assertEqual(hits[0]["doc_id"], doc_id)
        rag_ctx = self.agent.tools.knowledge.render_relevant_context("Gold Wedding Package")
        self.assertIn("35000", rag_ctx)

        self.client.delete(f"/knowledge/{doc_id}")
        self.assertEqual(self.client.get("/knowledge").json()["documents"], [])

        # Proactive engine: overdue reminder + daily briefing + deduplication + ack
        self.agent.tools.reminders.add_reminder(
            title="ক্লায়েন্ট অ্যালবাম ডেলিভারি",
            due_at="2020-01-01 10:00",
            category="client",
            priority="high",
        )
        scan1 = self.client.post("/voice/alerts/scan?force_briefing=true").json()
        self.assertGreaterEqual(scan1["new_alerts"], 2)
        scan2 = self.client.post("/voice/alerts/scan?force_briefing=true").json()
        self.assertEqual(scan2["new_alerts"], 0)
        alerts = self.client.get("/voice/alerts").json()["alerts"]
        self.assertGreaterEqual(len(alerts), 2)
        self.client.post(f"/voice/alerts/{alerts[0]['id']}/ack")
        self.assertEqual(len(self.client.get("/voice/alerts").json()["alerts"]), len(alerts) - 1)

    def test_youtube_connect_hub_options(self):
        from modules.youtube_connect import (
            extract_channel_hint,
            read_oauth_client_summary,
            save_oauth_client_credentials,
        )
        self.assertEqual(extract_channel_hint("https://www.youtube.com/@MrBeast"), ("handle", "@MrBeast"))
        self.assertEqual(extract_channel_hint("https://youtube.com/channel/UCX6OQ3DkcsbYNE6H8uQQuVA"), ("id", "UCX6OQ3DkcsbYNE6H8uQQuVA"))
        self.assertEqual(extract_channel_hint("edge_studio"), ("handle", "@edge_studio"))

        sec_path = self.cfg.db_path.parent / "yt_sec.json"
        save_oauth_client_credentials("12345.apps.googleusercontent.com", "GOCSPX-secret", dest_path=sec_path)
        summary = read_oauth_client_summary(sec_path)
        self.assertTrue(summary["configured"])
        self.assertEqual(summary["client_type"], "web")

        st_resp = self.client.get("/youtube/status")
        self.assertEqual(st_resp.status_code, 200)
        self.assertIn("connection", st_resp.json())
        self.assertIn("channels", st_resp.json())

        # Invalid/expired CSRF state must fail cleanly with 400
        cb_resp = self.client.get("/auth/youtube/callback?state=invalid&code=abc")
        self.assertEqual(cb_resp.status_code, 400)
