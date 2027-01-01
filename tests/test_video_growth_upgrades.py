"""Unit tests for multi-platform publishing (IG/WhatsApp/Telegram), AudienceHookOptimizer, and new voice tools."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from config.settings import Settings
from database.db import VideoBrainDB
from modules.audience_hook_optimizer import AudienceHookOptimizer
from modules.multi_publisher import MultiPlatformEngine
from modules.publisher import PlatformPublisher
from modules.voice_tools import VoiceToolRegistry


class VideoGrowthUpgradesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.db_path = root / "test.db"
        self.out_dir = root / "output"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.settings = Settings(
            db_path=self.db_path,
            output_dir=self.out_dir,
            dry_run=True,
            gemini_api_key="",
            fb_page_id="",
            fb_page_access_token="",
            ig_business_account_id="",
            whatsapp_phone_number_id="",
            whatsapp_access_token="",
            whatsapp_broadcast_to="",
            telegram_bot_token="",
            telegram_chat_id="",
            public_base_url="",
        )
        self.db = VideoBrainDB(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_audience_hook_optimizer_collects_and_persists_rule(self) -> None:
        opt = AudienceHookOptimizer(self.settings)
        res = opt.optimize_script_hook(
            topic="মিরপুরে ব্যাচেলর বাসা ভাড়া",
            current_hook="মিরপুরে বাসা খুঁজছেন?",
            custom_comments=[
                "মিরপুর ১০ এ ৫০০০ টাকার মধ্যে সিট আছে?",
                "ফ্যামিলি ফ্ল্যাটের ভাড়া কত?",
            ],
            save_learning_rule=True,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["comments_analyzed"], 2)
        self.assertTrue(len(res["recommended_hooks"]) >= 3)
        self.assertTrue(bool(res["rewritten_hook"]))
        self.assertIsNotNone(res["saved_learning_id"])
        active = self.db.get_active_learnings(limit=5)
        self.assertTrue(any(r["id"] == res["saved_learning_id"] for r in active))

    def test_publisher_destinations_detects_instagram_whatsapp_telegram(self) -> None:
        cfg = Settings(
            db_path=self.db_path,
            output_dir=self.out_dir,
            dry_run=True,
            ig_business_account_id="17841400000",
            fb_page_access_token="tok_fb",
            public_base_url="https://assistent.edgetec.org",
            whatsapp_phone_number_id="100200300",
            whatsapp_access_token="tok_wa",
            whatsapp_broadcast_to="8801700000000",
            telegram_bot_token="123:abc",
            telegram_chat_id="-100123",
        )
        pub = PlatformPublisher(cfg, self.db)
        dests = pub.destinations()
        self.assertIn("instagram", dests)
        self.assertIn("whatsapp", dests)
        self.assertIn("telegram", dests)

    def test_whatsapp_video_respects_dry_run(self) -> None:
        sample_mp4 = self.out_dir / "sample.mp4"
        sample_mp4.write_bytes(b"fake-mp4")
        res = MultiPlatformEngine(self.settings).send_whatsapp_video("8801700000000", sample_mp4, "Test caption")
        self.assertEqual(res["status"], "dry_run")

    def test_voice_tools_register_new_growth_tools(self) -> None:
        vt = VoiceToolRegistry(self.settings, self.db)
        names = {fn.__name__ for fn in vt.as_gemini_tools()}
        self.assertIn("analyze_comments_and_optimize_script_hook", names)
        self.assertIn("add_competitor_channel_to_tracker", names)
        self.assertIn("distribute_latest_video_multiplatform", names)


if __name__ == "__main__":
    unittest.main()
