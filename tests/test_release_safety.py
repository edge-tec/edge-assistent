"""Regression tests using only temporary state and simulated providers."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from tests.support import app
from config.settings import Settings
from modules import access, owner_voice
from modules.integration_status import integration_status
from modules.integration_health import IntegrationHealthEngine
from modules.meter import measured
from modules.operations import Ops
from modules.voice_agent import BanglaVoiceAgent


class ReleaseSafety(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root/"app.db"
        for context in [patch.object(access,"AUTH_PATH",self.root/"auth.db"),
                        patch.dict(os.environ,DRY_RUN="false",LOCAL_SKIP_AUTH="false",
                                   USE_CLONED_VOICE="true",DB_PATH=str(self.db),
                                   VOICES_DIR=str(self.root/"voices"),GEMINI_API_KEY="",
                                   VOICE_FALLBACK_URL="")]:
            context.start()
            self.addCleanup(context.stop)

    def test_no_live_until_admin_and_owner(self):
        cfg = Settings()
        self.assertTrue(cfg.dry_run)
        self.assertFalse(cfg.use_cloned_voice)
        access.enroll_password_only("temporary-test-only")
        self.assertTrue(Settings().dry_run)
        with patch.object(owner_voice,"embeddings",return_value=np.eye(1,256,dtype="f4")):
            owner_voice.enroll(cfg,[b"one",b"two"],"489031")
        self.assertFalse(Settings().dry_run)
        with patch.dict(os.environ,DRY_RUN="true"):
            self.assertTrue(Settings().dry_run)
        owner_voice.confirm(cfg,"489031",remove=True)
        self.assertTrue(Settings().dry_run)

    def test_corrupt_owner_blocks_live(self):
        owner_voice._path(Settings()).write_bytes(b"invalid")
        self.assertTrue(Settings().dry_run)

    def test_dashboard_matches_status_and_expires(self):
        cfg = Settings(fb_page_id="test",fb_page_access_token="fake")
        engine = IntegrationHealthEngine(cfg)
        with patch("modules.integration_status._probe",return_value="connected") as check:
            report = engine.test_all_apis()
            calls = check.call_count
            status = integration_status(cfg,live=True)
            self.assertEqual(check.call_count,calls)
            self.assertEqual(status["checked_at"],report["checked_at"])
            row = next(r for r in report["services"] if r["service"]=="facebook")
            self.assertEqual(row["status"],status["states"]["facebook_page"])
            cfg.fb_page_access_token=""
            updated=engine.get_saved_snapshots()
            self.assertEqual(next(r for r in updated["services"] if r["service"]=="facebook")["status"],"missing")
            self.assertEqual(updated["connected"],0)

    def test_outcomes_and_cancellations(self):
        ops=Ops(Settings())
        def timeout(**kw):
            raise TimeoutError("sensitive input")
        def generate_content_stream(**kw):
            yield SimpleNamespace(text="first")
            yield SimpleNamespace(text="next")
        with self.assertRaises(TimeoutError):
            measured(timeout,model="test")
        events = measured(generate_content_stream,model="test")
        next(events)
        events.close()
        self.assertEqual(sum(i["failures"] for i in ops.usage()),1)
        self.assertEqual({i["cause"] for i in ops.outcomes()},{"timeout","cancelled"})

    def test_early_stream_failure_uses_next_model(self):
        calls=[]
        def generate_content_stream(**kwargs):
            calls.append(kwargs["model"])
            if len(calls)==1:
                raise TimeoutError()
            yield SimpleNamespace(text="উত্তর।")
        agent=BanglaVoiceAgent(Settings(),cache_dir=self.root/"voice")
        agent._client=SimpleNamespace(models=SimpleNamespace(generate_content_stream=generate_content_stream))
        result=list(agent.stream_turn(transcript="হ্যালো",speak=False))
        self.assertEqual(result[-1]["full_reply"],"উত্তর।")
        self.assertEqual(len(set(calls)),2)

    def test_two_limits_stop_fanout(self):
        calls=[]
        def generate_content_stream(**kwargs):
            calls.append(kwargs["model"])
            raise RuntimeError("RESOURCE_EXHAUSTED")
            yield
        from modules import gemini_limits
        with patch.dict(gemini_limits._limits,clear=True):
            agent=BanglaVoiceAgent(Settings(),cache_dir=self.root/"voice")
            agent._client=SimpleNamespace(models=SimpleNamespace(generate_content_stream=generate_content_stream))
            for _ in range(2):
                result=list(agent.stream_turn(transcript="হ্যালো",speak=False))
                self.assertIn("সীমা",result[-1]["full_reply"])
            self.assertEqual(len(calls),2)

    def test_legacy_delivery_and_topics(self):
        from src.publisher import send_to_telegram,notify_webhook
        from cli import _load_all_topics
        self.assertGreaterEqual(len(_load_all_topics(Path("topics.txt"))),7)
        with patch("src.publisher.requests.post") as post:
            self.assertFalse(send_to_telegram("token","chat",None)[0])
            self.assertFalse(notify_webhook("test",None)[0])
            post.assert_not_called()
