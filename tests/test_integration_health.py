"""Offline checks. No credentials or live provider traffic required."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from tests.support import app
from config.settings import Settings
from modules import gemini_limits as limits
from modules.integration_status import integration_status, _probe
from modules.meter import measured
from modules.youtube_connect import inspect_youtube_connection


def reply(code, data, headers=None):
    return SimpleNamespace(status_code=code, headers=headers or {}, text=json.dumps(data),json=lambda:data)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.cfg = Settings(db_path=root/"test.db", gemini_model="test-model", gemini_api_key="fake-secret",
            youtube_api_key="yt-secret", youtube_channel_id="channel", youtube_token_file=root/"token",
            youtube_client_secrets_file=root/"secrets", pixabay_api_key="pix-secret", pexels_api_key="",
            fb_page_access_token="", fb_page_id="", telegram_bot_token="",telegram_chat_id="",
            whatsapp_phone_number_id="",whatsapp_access_token="",ig_business_account_id="")
        self.cfg.db_path.touch()
        def start(context):
            self.addCleanup(context.stop)
            return context.start()
        start(patch("modules.gemini_limits.Settings",return_value=self.cfg))
        start(patch.dict(limits._limits,clear=True))
        start(patch("modules.meter.Ops"))
        start(patch("modules.integration_status._voice_check",return_value="network_error"))
        self.post = start(patch("modules.integration_status.requests.post"))
        self.get = start(patch("modules.integration_status.requests.get"))

    def test_config_is_not_live(self):
        status = integration_status(self.cfg)
        self.assertFalse(status["connected"])
        self.assertEqual(status["states"]["gemini_ai"],"unverified")
        self.assertIn("pexels",status["missing"])
        self.get.assert_not_called()
        self.post.assert_not_called()

    def test_checked_cached_and_invalidated(self):
        self.post.return_value = reply(200,{"candidates":[{"content":{"parts":[{"text":"OK"}]}}]})
        self.get.side_effect = lambda url,**kw: reply(200,{"hits":[]} if "pixabay" in url else {"items":[{"id":"channel"}]})
        status = integration_status(self.cfg,live=True)
        for name in ("gemini_ai","pixabay","stock_media","youtube_data","youtube"):
            self.assertTrue(status["details"][name])
        self.assertFalse(status["details"]["youtube_oauth"])
        self.assertNotIn("secret", json.dumps(status))
        self.assertNotIn(b"fake-secret", self.cfg.db_path.read_bytes())
        self.assertEqual(status,integration_status(self.cfg,live=True))
        self.post.assert_called_once()
        self.assertFalse(integration_status(replace(self.cfg,gemini_api_key="changed"))["connected"])
        with patch("modules.integration_status.time.time",return_value=status["checked_at"]+61):
            self.assertFalse(integration_status(self.cfg)["connected"])

    def test_stale_history_is_never_live(self):
        with patch("modules.integration_status._probe", return_value="connected"):
            original = integration_status(self.cfg, live=True)
        with patch("modules.integration_status.time.time", return_value=original["checked_at"]+90):
            result = integration_status(self.cfg)
            self.assertFalse(result["connected"])
            self.assertEqual(result["previous"]["states"]["voice_tts"], "connected")
            self.assertIsNone(integration_status(replace(self.cfg, gemini_api_key="new"))["previous"])

    def test_voice_requires_audio_bytes(self):
        import asyncio
        from modules.integration_status import _voice_sample
        async def stream(data):
            yield {"type":"audio","data":data}
        with patch("edge_tts.Communicate") as voice:
            voice.return_value.stream.side_effect = [stream(b""), stream(b"x"*500)]
            self.assertEqual(asyncio.run(_voice_sample("bn")), "invalid_response")
            self.assertEqual(asyncio.run(_voice_sample("bn")), "connected")

    def test_smtp_auth_only(self):
        with patch("modules.integration_status.smtplib.SMTP") as smtp:
            client = smtp.return_value
            self.assertEqual(_probe("smtp_email", ("mail.invalid","user","secret","587")), "connected")
            client.starttls.assert_called_once()
            client.login.assert_called_once_with("user","secret")
            client.send_message.assert_not_called()

    def test_model_must_generate_text(self):
        self.post.return_value = reply(200, {"data":[{"id":"test"}]})
        values = ("http://127.0.0.1:11434/v1", "test")
        self.assertNotEqual(_probe("inhouse_ollama",values),"connected")
        self.post.return_value = reply(200, {"choices":[{"message":{"content":"OK"}}]})
        self.assertEqual(_probe("inhouse_ollama",values),"connected")
        self.assertEqual(self.post.call_args.kwargs["json"]["model"],"test")

    def test_connection_outage_does_not_exhaust_models(self):
        from modules.gemini_client import GeminiBrain
        from pydantic import BaseModel
        with patch("modules.gemini_client.genai.Client") as factory, patch("modules.gemini_client.time.sleep"):
            call = factory.return_value.models.generate_content
            call.side_effect = ConnectionError("fake-secret")
            class Answer(BaseModel):
                answer: str
            brain = GeminiBrain("fake","primary",db_path=self.cfg.db_path)
            with self.assertRaisesRegex(RuntimeError,"connection"):
                brain.generate_structured("test",Answer)
            self.assertEqual(call.call_count,2)

    def test_failed_probes(self):
        self.post.return_value = reply(403,{"error":"secret"})
        self.get.side_effect = requests.Timeout("secret")
        status = integration_status(self.cfg,live=True)
        self.assertEqual(status["states"]["gemini_ai"],"access_denied")
        self.assertEqual(status["states"]["pixabay"],"timeout")
        self.assertFalse(status["connected"])
        self.assertNotIn("secret",json.dumps(status))
        self.get.side_effect = None
        self.get.return_value = reply(200,{"items":[{"id":"wrong"}]})
        self.assertNotEqual(_probe("youtube_data",("key","channel")),"connected")
        self.get.return_value = reply(401,{})
        self.assertEqual(_probe("youtube_oauth",('{"token":"expired"}',"channel")),"access_denied")

    def test_oauth_never_inferred_from_file_or_public_preview(self):
        self.cfg.youtube_token_file.write_text('{"token":"expired"}')
        self.assertFalse(inspect_youtube_connection(self.cfg,False)["oauth_connected"])
        with patch("modules.youtube_connect.resolve_youtube_channel",return_value={
            "source":"public_rss","channel_id":"channel","recent_videos":[]}):
            status=inspect_youtube_connection(self.cfg,True)
            self.assertFalse(status["oauth_connected"])
            self.assertFalse(status["read_only_connected"])

    def test_rate_limit_shared_with_diagnostics(self):
        self.post.return_value = reply(429,{},{"Retry-After":"92"})
        self.get.return_value = reply(403,{})
        status=integration_status(self.cfg,True)
        self.assertEqual(status["states"]["gemini_ai"],"rate_limited")
        self.assertGreaterEqual(status["gemini_retry_seconds"],91)
        limits._limits.clear()  # emulate a fresh worker using the same DB
        call=Mock()
        with self.assertRaises(limits.RateLimited):
            measured(call,_key="fake-secret",model="test-model")
        call.assert_not_called()
        self.assertEqual(limits.remaining("other","test-model"),0)
        self.assertEqual(limits.remaining("fake-secret","other"),0)

    def test_stream_retry_info(self):
        def generate_content_stream(**kwargs):
            exc = RuntimeError("RESOURCE_EXHAUSTED")
            exc.details={"error":{"details":[{"retryDelay":"14.5s"}]}}
            yield SimpleNamespace(text="partial")
            raise exc
        with self.assertRaises(limits.RateLimited):
            list(measured(generate_content_stream,_key="stream",model="test"))
        self.assertEqual(limits.remaining("stream","test"),15)

    def test_backoff_then_recovery(self):
        with patch("modules.gemini_limits.time.time",return_value=1000) as clock:
            call=Mock(side_effect=[RuntimeError("429"), RuntimeError("429"), "ok"])
            for delay in (30,60):
                with self.assertRaises(limits.RateLimited):
                    measured(call,_key="k",model="test")
                self.assertEqual(limits.remaining("k","test"),delay)
                clock.return_value += delay
            self.assertEqual(measured(call,_key="k",model="test"),"ok")

    def test_live_api_route(self):
        from fastapi.testclient import TestClient
        self.get.return_value=reply(401,{})
        self.post.return_value=reply(401,{})
        with patch("api.voice_api._live_settings",return_value=self.cfg), patch("modules.access.local_request",return_value=True):
            res=TestClient(app).get("/integrations/status?live=true")
            self.assertEqual(res.status_code,200)
            self.assertEqual(res.json()["states"]["gemini_ai"],"access_denied")

    def test_model_fallback_skips_limited_primary(self):
        from modules.gemini_client import GeminiBrain
        from pydantic import BaseModel
        class Result(BaseModel):
            answer: str
        calls = []
        def generate_content(model, **kwargs):
            calls.append(model)
            if model == "primary":
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            return SimpleNamespace(text='{"answer":"OK"}')
        with patch("modules.gemini_client.genai.Client") as factory:
            factory.return_value.models.generate_content = generate_content
            brain = GeminiBrain("fake", model="primary")
            for _ in range(2):
                self.assertEqual(brain.generate_structured("test", Result).answer, "OK")
        self.assertEqual(calls.count("primary"),1)
        self.assertEqual(len(calls),3)

    def test_rolling_shared_limits(self):
        from modules import api_quota as quota
        path=self.cfg.db_path
        send=Mock(return_value=SimpleNamespace())
        quota.configure(path,1,2)
        with patch("modules.api_quota.time.time",return_value=100000) as clock:
            measured(send,_key="fake-secret",model="primary")
            with self.assertRaises(quota.BudgetExceeded) as caught:
                measured(send,_key="fake-secret",model="secondary")
            self.assertEqual(caught.exception.seconds,60)
            clock.return_value+=60
            measured(send,_key="fake-secret",model="secondary")
            self.assertEqual(quota.status(path)["retry_seconds"],86340)
            quota.configure(path,0,1)
            self.assertEqual(quota.status(path)["retry_seconds"],86400)
            clock.return_value+=86400
            self.assertEqual(quota.status(path)["day_used"],0)
        self.assertEqual(send.call_count,2)
        self.assertNotIn(b"fake-secret",path.read_bytes())

    def test_concurrent_reservations(self):
        from modules import api_quota as quota
        from concurrent.futures import ThreadPoolExecutor
        path=self.cfg.db_path
        quota.configure(path,4,0)
        def reserve(_):
            try:
                quota.status(path,reserve=True)
                return True
            except quota.BudgetExceeded:
                return False
        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(reserve,range(24))),4)
        self.assertEqual(quota.status(path)["minute_used"],4)

    def test_probe_recovery_and_isolation(self):
        import sqlite3
        self.get.side_effect=[reply(429,{},{"retry-after":"20"}),reply(200,{"hits":[]})]
        def probe(name,values,path):
            if name=="pixabay":
                return _probe(name,values,path)
            if name=="youtube_data":
                raise RuntimeError("secret")
            return "connected"
        with patch("modules.integration_status._probe",side_effect=probe) as mocked, patch("time.time",return_value=100000) as clock:
            status=integration_status(self.cfg,live=True)
            self.assertEqual(status["retry_seconds"]["pixabay"],20)
            self.assertEqual(status["states"]["youtube_data"],"unverified")
            mocked.reset_mock()
            limits._limits.clear()
            integration_status(self.cfg,live=True)
            mocked.assert_not_called()
            clock.return_value+=21
            self.assertTrue(integration_status(self.cfg,live=True)["details"]["pixabay"])
            mocked.assert_called_once()
            with sqlite3.connect(self.cfg.db_path) as db:
                db.execute("UPDATE integration_checks SET states='{'")
            self.assertIsNone(integration_status(self.cfg)["checked_at"])

    def test_transient_switch_and_permanent_failure(self):
        from modules.gemini_client import GeminiBrain
        from pydantic import BaseModel
        class Result(BaseModel):
            answer: str
        with patch("modules.gemini_client.genai.Client") as factory:
            send=factory.return_value.models.generate_content
            brain=GeminiBrain("fake","primary",db_path=self.cfg.db_path)
            send.side_effect=[RuntimeError("503"),SimpleNamespace(text='{"answer":"ok"}')]
            self.assertEqual(brain.generate_structured("test",Result).answer,"ok")
            self.assertNotEqual(*[call.kwargs["model"] for call in send.call_args_list])
            for code in (400,401,403):
                send.reset_mock()
                send.side_effect=RuntimeError(f"{code} fake-secret")
                with self.assertRaises(RuntimeError) as caught:
                    brain.generate_structured("test",Result)
                self.assertNotIn("fake-secret",str(caught.exception))
                send.assert_called_once()

    def test_alternate_cooldown_blocks_audio(self):
        from modules.voice_fallback import alternate
        cfg=replace(self.cfg,voice_fallback_url="https://example.invalid",voice_fallback_model="test",
                    voice_fallback_stt="test",voice_fallback_key="fake-secret")
        self.post.return_value=reply(429,{},{"Retry-After":"90"})
        self.assertIsNone(alternate(cfg,text="hello"))
        self.assertIsNone(alternate(cfg,audio=b"sample"))
        self.post.assert_called_once()
        self.assertNotIn(b"fake-secret",cfg.db_path.read_bytes())

    def test_report_window_and_redaction(self):
        from modules.integration_health import IntegrationHealthEngine
        log=self.cfg.db_path.with_suffix(".log")
        log.write_text("ERROR 429 fake-secret")
        engine=IntegrationHealthEngine(replace(self.cfg,log_file=log))
        with engine.connect() as db:
            db.executemany("INSERT INTO api_retry_events(service,event_type) VALUES('test',?)",[("retry",)]*44)
            db.execute("INSERT INTO api_retry_events(service,event_type,created_at) VALUES('test','retry','2000-01-01')")
        report=engine.get_quota_and_error_report()
        self.assertEqual(report["retry_count"],44)
        self.assertEqual(len(report["recent_events"]),40)
        self.assertNotIn("fake-secret",json.dumps(report))

    def test_quota_form_persists_without_api_calls(self):
        from streamlit.testing.v1 import AppTest
        from modules import api_quota
        ui=AppTest.from_string("""
import streamlit as st
from ui.integration_health_ui import render_integration_health_dashboard
render_integration_health_dashboard(st.session_state.cfg,lambda *args:None)
""",default_timeout=10)
        ui.session_state["cfg"]=replace(self.cfg,voices_dir=self.cfg.db_path.parent/"voices")
        with patch("ui.integration_health_ui.render_youtube_connect_hub"):
            ui.run()
            self.assertFalse(ui.exception)
            next(x for x in ui.number_input if x.label=="প্রতি ৬০ সেকেন্ড").set_value(12)
            next(x for x in ui.button if x.label=="সীমা সেভ করুন").click().run()
            self.assertFalse(ui.exception)
        self.assertEqual(api_quota.status(self.cfg.db_path)["minute_limit"],12)
        self.post.assert_not_called()
        self.get.assert_not_called()

    def test_database_failure_blocks_billed_call(self):
        import sqlite3
        from modules import api_quota
        api_quota.configure(self.cfg.db_path,10,20)
        with sqlite3.connect(self.cfg.db_path) as db:
            db.execute("DROP TABLE ai_requests")
        call=Mock()
        with self.assertRaises(api_quota.BudgetUnavailable):
            measured(call,_key="k",model="primary")
        call.assert_not_called()

    def test_embedding_and_probe_respect_budget(self):
        from modules import api_quota
        from modules.knowledge_rag import BusinessKnowledgeRAG
        api_quota.configure(self.cfg.db_path,1,0)
        with patch("modules.knowledge_rag.genai.Client") as factory:
            embed=factory.return_value.models.embed_content
            embed.return_value=SimpleNamespace(embeddings=[SimpleNamespace(values=[3,4])])
            rag=BusinessKnowledgeRAG(self.cfg)
            self.assertEqual(rag._embed_single("sample"),[0.6,0.8])
            self.assertIsNone(rag._embed_single("blocked"))
            embed.assert_called_once()
        self.assertEqual(integration_status(self.cfg,live=True)["states"]["gemini_ai"],"quota_limited")
        self.post.assert_not_called()
