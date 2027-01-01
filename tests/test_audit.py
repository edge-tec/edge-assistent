"""Offline regression checks. Run with python -m unittest discover -s tests."""
import hashlib
import hmac
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from tests.support import app
from modules import access
from config.settings import Settings
from database.db import VideoBrainDB
from modules.weekly_report import WeeklyReportEngine
from modules.output_media import list_output_videos


class Audit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = Settings(db_path=self.root / "test.db", output_dir=self.root / "output",
                            gemini_api_key="", dry_run=True, meta_app_secret="test-secret")
        VideoBrainDB(self.cfg.db_path)
        for key, value in [("modules.access.AUTH_PATH", self.root / "auth.db"),
                           ("api.voice_api.settings", self.cfg),
                           ("api.voice_api._live_settings", lambda: self.cfg),
                           ("api.fb_webhook.live_settings", lambda: self.cfg),
                           ("modules.weekly_report.REPORTS_DIR", self.root / "reports")]:
            mock = patch(key, value)
            mock.start()
            self.addCleanup(mock.stop)
        with access.store() as db:
            token = access.issue(db, "admin", 300)
        self.client = TestClient(app, headers={"Authorization": "Bearer "+token})
        self.addCleanup(self.client.close)

    def test_routes(self):
        routes = [(r.path, method) for r in app.routes for method in getattr(r, "methods", ("WS",))]
        self.assertEqual(len(routes), len(set(routes)))
        for path in ("/health", "/live", "/voice/health", "/voice/memory", "/voice/actions",
                     "/voice/reminders", "/spy/channels", "/spy/outliers", "/reports/ledger",
                     "/whatsapp/leads", "/manifest.webmanifest", "/sw.js", "/openapi.json"):
            self.assertEqual(self.client.get(path).status_code, 200, path)

    def test_reports(self):
        engine = WeeklyReportEngine(self.cfg)
        for days in [-7, -6, 0, 1]:
            engine.add_entry("income", "studio", 10, entry_date=str(date.today()+timedelta(days=days)))
        with engine.connect() as db:
            db.execute("INSERT INTO videos(platform,platform_video_id,format,topic,title,file_path) VALUES('youtube','a','short','t','t','x')")
            db.execute("INSERT INTO analytics_snapshots(video_id,views,comments) VALUES(1,20,4),(1,25,6)")
        m = engine.get_period_metrics(7)
        self.assertEqual((m["total_income"], m["total_views"], m["total_comments"], m["videos_published"]), (20,25,6,1))
        self.assertEqual(engine.get_period_metrics(1)["total_income"], 10)
        with patch("modules.voice_agent.EdgeBanglaTTS.synthesize", return_value=None):
            report = engine.generate_weekly_report()
        self.assertTrue(Path(report["pdf_path"]).read_bytes().startswith(b"%PDF"))
        self.cfg.dry_run = False
        self.cfg.telegram_bot_token = self.cfg.telegram_chat_id = "test"
        with patch("requests.post") as post:
            post.return_value.ok = False
            self.assertEqual(engine.send_report_to_telegram(report)["status"], "error")
            post.return_value.ok = True
            post.return_value.json.return_value = {"ok": True}
            self.assertEqual(engine.send_report_to_telegram(report)["status"], "sent")

    def test_invalid_entries(self):
        for data in ({"amount": -1}, {"amount": 1, "entry_type": "typo"}, {"amount": 1, "entry_date": "2026-02-31"}):
            self.assertEqual(self.client.post("/reports/ledger", json=data).status_code, 422)
        self.assertEqual(self.client.get("/reports/ledger?days=0").status_code, 422)
        self.assertEqual(self.client.post("/voice/reminders", json={"title":" "}).status_code, 422)

    def test_nested_media(self):
        root = self.cfg.output_dir
        path = root / "run" / "video one.mp4"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"test")
        private = self.root / "private.mp4"
        private.write_bytes(b"private")
        (root / "link.mp4").symlink_to(private)
        self.assertEqual(list_output_videos(root), [path])
        self.assertEqual(self.client.get("/media/output/run/video%20one.mp4").content, b"test")
        self.assertEqual(self.client.get("/media/output/link.mp4").status_code, 404)

    def test_webhooks(self):
        body = b'{"entry":[]}'
        sig = hmac.new(b"test-secret", body, hashlib.sha256).hexdigest()
        for path in ("/webhook", "/webhook/whatsapp"):
            self.assertEqual(self.client.post(path, content=body).status_code, 403)
            self.assertEqual(self.client.post(path, content=body, headers={"X-Hub-Signature-256":"sha256="+sig}).status_code, 200)
            self.cfg.meta_app_secret = ""
            self.assertEqual(self.client.post(path, content=body).status_code, 503)
            self.cfg.meta_app_secret = "test-secret"

    def test_dry_run(self):
        with patch("requests.post") as post:
            for path, data in [("/publish/tiktok", {"video_path":"x","caption":"test"}),
                               ("/publish/instagram", {"video_path":"x","caption":"test"}),
                               ("/whatsapp/send", {"to_phone":"123","text":"test"})]:
                self.assertEqual(self.client.post(path,json=data).status_code,403)
                with patch("modules.owner_voice.require_action"):
                    self.assertEqual(self.client.post(path,json=data).json().get("status"), "dry_run", path)
            post.assert_not_called()

    def test_failed_render_is_not_published(self):
        from modules.media_engine import MediaEngine
        raw, final = self.root / "raw.mp4", self.root / "final.mp4"
        raw.write_bytes(b"raw")
        with patch("modules.media_engine.resolve_ffmpeg", return_value=None):
            with self.assertRaises(RuntimeError):
                MediaEngine._postprocess_ffmpeg(raw, self.root / "test.ass", "Arial", None, None, 1080, final)
        self.assertTrue(raw.exists())
        self.assertFalse(final.exists())

    def test_memory_and_reminders(self):
        client = self.client
        memory = client.post("/voice/memory", json={"fact_key":"studio","fact_value":"test"}).json()["fact"]
        self.assertEqual(client.get("/voice/memory").json()["facts"][0]["id"], memory["id"])
        self.assertEqual(client.delete(f"/voice/memory/{memory['id']}").status_code,403)
        with patch("modules.owner_voice.require_action"):
            client.delete(f"/voice/memory/{memory['id']}")
        self.assertFalse(client.get("/voice/memory").json()["facts"])
        reminder = client.post("/voice/reminders", json={"title":"test"}).json()["reminder"]
        self.assertEqual(client.get("/voice/reminders").json()["pending_count"], 1)
        client.post(f"/voice/reminders/{reminder['id']}/done")
        self.assertEqual(client.get("/voice/reminders").json()["pending_count"], 0)
