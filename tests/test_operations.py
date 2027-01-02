import os
import sqlite3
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
from modules.meter import measured
from modules.operations import Ops


class OperationsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = Settings(db_path=self.root/"test.db",dry_run=True,output_dir=self.root/"output")
        self.ops = Ops(self.cfg)
        for change in [patch.object(access,"AUTH_PATH",self.root/"auth.db"),
                       patch("api.voice_api._live_settings",return_value=self.cfg)]:
            change.start()
            self.addCleanup(change.stop)

    def test_incident_deduplication_and_reopening(self):
        from modules.proactive_engine import ProactiveEngine
        engine = ProactiveEngine(self.cfg)
        for _ in range(2):
            self.ops.check_incidents({"Disk": "Low disk"})
        alerts = engine.list_alerts()
        self.assertEqual(len(alerts), 1)
        self.ops.check_incidents({"Disk": None})
        self.assertFalse(engine.list_alerts())
        self.ops.check_incidents({"Disk": "Low disk"})
        self.assertNotEqual(engine.list_alerts()[0]["id"], alerts[0]["id"])

    def test_scheduled_upload_starts_private(self):
        from modules.publisher import PlatformPublisher
        self.cfg.youtube_token_file = self.root / "token"
        self.cfg.youtube_token_file.touch()
        self.cfg.dry_run = False
        script = SimpleNamespace(title="title", description="description", hashtags=[], tags=[])
        when = "2099-01-01T12:00:00Z"
        with patch("google.oauth2.credentials.Credentials.from_authorized_user_file"), patch(
                "googleapiclient.discovery.build") as build, patch("googleapiclient.http.MediaFileUpload"):
            insert = build.return_value.videos.return_value.insert
            insert.return_value.execute.return_value = {"id":"scheduled-id"}
            pub = PlatformPublisher(self.cfg, None)
            self.assertEqual(pub.upload_youtube(script, self.root/"test.mp4", publish_at=when), "scheduled-id")
            status = insert.call_args.kwargs["body"]["status"]
            self.assertEqual((status["privacyStatus"],status["publishAt"]),("private",when))

    def test_studio_job_recovery_and_dedup(self):
        jid = self.ops.enqueue_studio(niche="Robotics")
        self.assertEqual(jid, self.ops.enqueue_studio(niche="Robotics"))
        with patch("config.settings.live_settings",return_value=self.cfg), patch(
                "modules.youtube_studio_engine.AutonomousYouTubeStudio.run_project", autospec=True) as run:
            run.side_effect = TimeoutError
            self.ops.process_one(self.ops.execute)
            self.assertEqual(self.ops.jobs()[0]["status"], "retry")
            with self.ops.db() as db:
                db.execute("UPDATE ops_jobs SET due=0")
            def success(studio, **options):
                self.assertEqual(options["niche"], "Robotics")
                studio.on_stage("project-1","RENDERING")
                return {"publishing_status":"READY_TO_PUBLISH", "final_video_file":"test.mp4"}
            run.side_effect = success
            self.ops.process_one(self.ops.execute)
            job = self.ops.jobs()[0]
            self.assertEqual((job["status"], job["tries"], job["project"]), ("done",2,"project-1"))

    def test_studio_upload_interrupted_held_for_review(self):
        self.cfg.dry_run = False
        self.cfg.youtube_channel_id = "test"
        self.cfg.youtube_token_file = self.root / "token"
        self.cfg.youtube_token_file.touch()
        self.ops.enqueue_studio("science", publishing_mode="fully_autonomous")
        def interrupted(studio, **kwargs):
            studio.on_stage("test-project","UPLOADING")
            raise TimeoutError
        with patch("config.settings.live_settings",return_value=self.cfg), patch(
                "modules.youtube_studio_engine.AutonomousYouTubeStudio.run_project", autospec=True,
                side_effect=interrupted):
            self.ops.process_one(self.ops.execute)
            self.ops.recover()
            self.assertEqual(self.ops.jobs()[0]["status"], "review")
            self.assertIsNone(self.ops.claim())

    def enroll(self):
        self.password = "test-admin-only"
        seed = os.urandom(20)
        step = int(time.time())//30
        with patch("modules.access.time.time",return_value=(step-1)*30):
            access.enroll(self.password,seed,access.otp(seed,step-1))
        return {"password":self.password,"code":access.otp(seed,step)}

    def test_login_replay_logout(self):
        with TestClient(app) as client:
            for path in ("/reports/ledger","/voice/memory","/docs","/openapi.json","/media/output/out.mp4"):
                self.assertEqual(client.get(path).status_code,401)
            creds = self.enroll()
            self.assertEqual(client.post("/auth/login",json=dict(creds,password="incorrect")).status_code,401)
            result = client.post("/auth/login",json=creds)
            self.assertEqual(result.status_code,200)
            self.assertEqual(client.post("/auth/login",json=creds).status_code,401)
            headers = {"Authorization":"Bearer "+result.json()["access_token"]}
            self.assertEqual(client.get("/openapi.json",headers=headers).status_code,200)
            client.post("/auth/logout",headers=headers,follow_redirects=False)
            self.assertEqual(client.get("/openapi.json",headers=headers).status_code,401)

    def test_browser_cookie_and_media_scope(self):
        creds = self.enroll()
        self.cfg.output_dir.mkdir()
        (self.cfg.output_dir/"a.mp4").write_bytes(b"test")
        grant = access.media_grant("a.mp4")
        with TestClient(app) as c:
            self.assertEqual(c.get("/media/output/a.mp4?grant="+grant).content,b"test")
            self.assertEqual(c.get("/media/output/b.mp4?grant="+grant).status_code,401)
            self.assertEqual(c.get("/reports/ledger?grant="+grant).status_code,401)
            self.assertIn("Sign in",c.get("/live").text)
            r = c.post("/auth/login",json=creds,headers={"X-Edge-UI":"1"})
            self.assertIn("HttpOnly",r.headers["set-cookie"])
            self.assertNotIn("access_token",r.json())
            page = c.get("/live")
            self.assertIn("edgeFetch",page.text)
            self.assertNotIn("__EDGE_TOKEN__",page.text)
            self.assertEqual(c.post("/auth/logout").status_code,401)
            c.post("/auth/logout",headers={"X-Edge-UI":"1"},follow_redirects=False)
            self.assertEqual(c.get("/voice/actions").status_code,401)

    def test_retry_backoff_cancel_and_failure_limit(self):
        def fail(job):
            raise TimeoutError()
        job_id = self.ops.enqueue("script","test")
        for n in range(3):
            self.ops.process_one(fail)
            row = self.ops.jobs()[0]
            self.assertEqual(row["tries"],n+1)
            self.assertEqual(row["status"],"retry" if n<2 else "failed")
            self.assertFalse(self.ops.process_one(fail))
            with self.ops.db() as db:
                db.execute("UPDATE ops_jobs SET due=0")
        self.assertEqual(self.ops.action(job_id,"retry"),1)
        self.assertEqual(self.ops.action(job_id,"cancel"),1)
        self.assertIsNone(self.ops.claim())

    def test_no_duplicate_publish(self):
        job_id = self.ops.enqueue("video","test")
        def uncertain(job):
            self.ops.publishing(job["id"],"out.mp4")
            raise TimeoutError()
        self.ops.process_one(uncertain)
        self.assertEqual(self.ops.jobs()[0]["status"],"review")
        self.assertFalse(self.ops.action(job_id,"retry"))
        self.assertIsNone(self.ops.claim())

    def test_recovery(self):
        self.ops.enqueue("report")
        self.ops.claim()
        self.ops.recover()
        self.assertEqual(self.ops.jobs()[0]["status"],"retry")
        self.ops.process_one(lambda job:"report.pdf")
        self.assertEqual(self.ops.jobs()[0]["result"],"report.pdf")

    def test_snapshot(self):
        self.ops.enqueue("script","saved topic")
        self.ops.daily_backup()
        self.ops.daily_backup()
        self.assertEqual(len(self.ops.snapshots()),1)
        for _ in range(8):
            self.ops.backup()
        self.assertEqual(len(self.ops.snapshots()),7)
        copy = sqlite3.connect(self.ops.snapshots()[0])
        try:
            self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(copy.execute("SELECT topic FROM ops_jobs").fetchone()[0],"saved topic")
        finally:
            copy.close()

    def test_usage(self):
        self.ops.set_price("test",1,2)
        def generate_content_stream(**kwargs):
            for n in (1,2):
                yield SimpleNamespace(usage_metadata=SimpleNamespace(prompt_token_count=10,candidates_token_count=n))
        with patch("modules.meter.Ops",return_value=self.ops):
            list(measured(generate_content_stream,model="test"))
            list(measured(generate_content_stream,model="unknown"))
        rows = {r["model"]:r for r in self.ops.usage()}
        self.assertEqual(rows["test"]["calls"],1)
        self.assertAlmostEqual(rows["test"]["estimated_usd"],0.000014)
        self.assertIsNone(rows["unknown"]["estimated_usd"])
        self.assertEqual(rows["unknown"]["unpriced"],1)

    def test_damaged_snapshot_and_retention(self):
        from modules.snapshots import verified
        damaged=self.ops.backup()
        self.assertTrue(verified(damaged))
        damaged.write_bytes(b"broken")
        self.assertEqual(self.ops.health()["last_backup"],0)
        self.ops.daily_backup()
        self.assertTrue(verified(self.ops.latest_verified()))
        for _ in range(7):
            self.ops.backup()
        self.assertEqual(sum(map(verified,self.ops.snapshots())),7)
        self.assertTrue(damaged.exists())

    def test_safe_restore(self):
        from modules.snapshots import recover_copy,verified
        source=self.ops.backup()
        target=self.root/"restored.db"
        sidecar=self.root/"restored.db-wal"
        sidecar.touch()
        with self.assertRaises(FileExistsError):
            recover_copy(source,target)
        sidecar.unlink()
        recover_copy(source,target)
        self.assertTrue(verified(target))
        with self.assertRaises(FileExistsError):
            recover_copy(source,self.cfg.db_path)
        invalid=self.root/"empty.sqlite"
        invalid.touch()
        self.assertFalse(verified(invalid))
        with self.assertRaises(ValueError):
            recover_copy(invalid,self.root/"bad.db")

    def test_hostvra_rejects_skip_auth_before_launch(self):
        import start_hostvra
        with patch.dict(os.environ,LOCAL_SKIP_AUTH="true"), patch("start_hostvra.subprocess.Popen") as start:
            self.assertEqual(start_hostvra.main(),1)
            start.assert_not_called()

    def test_local_limit_preserves_attempt(self):
        from modules.api_quota import BudgetExceeded
        self.ops.enqueue("script","test")
        def wait(job):
            raise BudgetExceeded(120)
        start=time.time()
        self.ops.process_one(wait)
        row=self.ops.jobs()[0]
        self.assertEqual((row["status"],row["tries"]),("retry",0))
        self.assertGreaterEqual(row["due"],start+120)
        self.assertIsNone(self.ops.claim())
