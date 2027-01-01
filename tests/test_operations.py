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
