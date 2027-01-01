"""Offline regression tests for delivery, voice privacy, scheduling and review."""
import logging
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.support import app
from api.fb_webhook import process_facebook_event
from api.server import root_health
from config.settings import Settings
from database.db import VideoBrainDB
from modules.community_bot import CommentAnalysis, CommunityBot
from modules.multi_publisher import MultiPlatformEngine
from modules.publisher import PlatformPublisher
from modules.video_folder import list_review_videos
from modules.yt_comment_poller import YouTubeCommentPoller
from src.voice_cloner import VoiceCloneManager


class AuditFixes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = Settings(db_path=self.root/"db.sqlite", output_dir=self.root/"output",
                            dry_run=False, youtube_token_file=self.root/"token",
                            fb_page_id="page", fb_page_access_token="test",
                            telegram_bot_token="test", telegram_chat_id="test")
        self.cfg.youtube_token_file.touch()
        self.db = VideoBrainDB(self.cfg.db_path)
        self.pub = PlatformPublisher(self.cfg, self.db)
        self.video = self.root/"clip.mp4"
        self.video.touch()
        self.script = SimpleNamespace(format="short", title="Title", hook_text="Hook",
                                      description="Description", hashtags=[])

    def test_delivery(self):
        sub = self.video.with_suffix(".srt")
        sub.touch()
        with patch.object(self.pub, "upload_youtube", side_effect=["y1","y2","y3"]), \
             patch.object(self.pub, "upload_facebook", side_effect=[None,"f2","f3"]), \
             patch.object(self.pub, "send_telegram", side_effect=[(True,""),(False,""),(True,"")]):
            for retained in (True, True, False):
                self.pub.publish_all(self.script, "topic", self.video)
                self.assertEqual(self.video.exists(), retained)
                self.assertEqual(sub.exists(), retained)

    @patch("modules.publisher.requests.post")
    def test_telegram_notification_is_not_video(self, post):
        with self.video.open("wb") as stream:
            stream.truncate(50*1024*1024)
        self.assertFalse(self.pub.send_telegram(self.script, self.video)[0])
        self.assertTrue(post.call_args.args[0].endswith("/sendMessage"))
        self.video.write_bytes(b"test")
        post.return_value.json.return_value = {"ok": False}
        self.assertFalse(self.pub.send_telegram(self.script, self.video)[0])

    @patch("src.voice_cloner.genai.Client")
    @patch("src.voice_cloner._convert_to_24k_mono_wav")
    def test_voice_rollback(self, convert, client):
        folder = self.root/"voices"
        manager = VoiceCloneManager(folder)
        def create():
            return manager.create_cloned_voice("test","বাংলা",b"a","a.wav",b"b","b.wav")
        convert.side_effect = ValueError("invalid")
        with self.assertRaises(ValueError):
            create()
        self.assertFalse(list(folder.iterdir()))
        convert.side_effect = lambda a,b: b.write_bytes(a.read_bytes())
        remote = client.return_value.voices.create
        remote.return_value = SimpleNamespace(id="saved")
        saved = create()
        before = set(folder.rglob("*"))
        remote.side_effect = RuntimeError("offline")
        with self.assertRaises(RuntimeError):
            create()
        self.assertEqual(set(folder.rglob("*")), before)
        remote.side_effect = None
        with patch.object(manager, "_save_profiles", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                create()
        self.assertEqual(set(folder.rglob("*")), before)
        self.assertEqual(manager.get_default_profile(), saved)
        manager.delete_profile("saved")
        self.assertFalse(Path(saved.source_wav).exists())

    def test_reply_retry(self):
        bot = CommunityBot(replace(self.cfg,dry_run=True), self.db, Mock())
        bot._analyze_text = Mock(return_value=CommentAnalysis(reply_text="ধন্যবাদ"))
        bot._reply_youtube_comment = Mock(side_effect=[False,True])
        for expected in ("dry_run","failed_post","replied","skipped"):
            reply = bot.handle_incoming_event("youtube","comment","cid","name","text",respect_delay=False)
            self.assertEqual(reply["status"],expected)
            bot._settings = self.cfg
        self.assertEqual(len(self.db.list_interactions()),1)
        self.assertEqual(bot._reply_youtube_comment.call_count,2)

    def test_other_reply_channels(self):
        responder = Mock()
        responder.analyze.return_value = SimpleNamespace(is_good_suggestion=False, extracted_topic="", priority_score=0,
            should_reply=True,reply_text="ধন্যবাদ")
        dry = replace(self.cfg,dry_run=True)
        process_facebook_event("comment","fb","a","text",cfg=dry,responder=responder)
        poller = YouTubeCommentPoller(self.cfg,responder=responder)
        poller.process_single_comment("yt","a","text",respect_delay=False)
        engine = MultiPlatformEngine(dry)
        with patch("modules.multi_publisher.GeminiBrain") as brain:
            brain.return_value.generate_structured.return_value = SimpleNamespace(
                should_reply=True,reply_text="ধন্যবাদ",is_lead=False)
            engine.handle_incoming_whatsapp_message("123","a","text","wa")
        for key in ("fb","yt","wa"):
            self.assertFalse(self.db.has_replied(key))
        responder.analyze.return_value.should_reply = False
        poller.process_single_comment("spam","a","text",respect_delay=False)
        self.assertTrue(self.db.has_replied("spam"))
        self.assertEqual(self.db.list_interactions(),[])

    def test_schedule_format(self):
        import cli, autopilot_cli
        with patch.dict(os.environ, VIDEO_FORMAT="long"):
            self.assertEqual(cli.parse_args(["--topic","test"]).format,"long")
            self.assertEqual(autopilot_cli.parse_args([]).format,"long")
            self.assertEqual(autopilot_cli.parse_args(["--format","short"]).format,"short")

    def test_test_logging(self):
        self.assertFalse(any(isinstance(h,logging.FileHandler) and Path(h.baseFilename).name=="app.log"
                             for h in logging.getLogger().handlers))

    def test_skill_titles(self):
        for key,board in [("one",'{"title":"বাংলা","topic":"নদী"}'),("two","{}"),("three","bad")]:
            folder = self.cfg.output_dir/("skill_"+key)
            folder.mkdir(parents=True)
            (folder/"film.mp4").touch()
            (folder/"storyboard.json").write_text(board)
        videos = list_review_videos(self.cfg,self.db)
        self.assertEqual(len({v["title"] for v in videos}),3)
        self.assertIn(("বাংলা · one","নদী"),[(v["title"],v["topic"]) for v in videos])

    def test_health_routes(self):
        endpoints = root_health()["endpoints"]
        self.assertEqual(len(endpoints),len(set(endpoints)))
        self.assertIn("/health", [route.path for route in app.routes if hasattr(route,"path")])
