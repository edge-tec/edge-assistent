import os
import tempfile
import unittest
from unittest.mock import Mock,patch
from pathlib import Path
from types import SimpleNamespace
from fastapi.testclient import TestClient
from tests.support import app
from config.settings import Settings
from modules import access, api_quota, cloud_runtime as cloud, gemini_limits
from modules.operations import Ops
from modules.task_engine import PersistentTaskEngine
from modules.provider_failover import ProviderFailoverManager, classify_http_or_exception
import start_hostvra


class CloudTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.cfg = Settings(db_path=self.base/"test.db",dry_run=True,gemini_api_key="cloud-test",
                            gemini_api_keys="",inhouse_llm_enabled=True,ai_primary_provider="gemini")
        self.ops = Ops(self.cfg)

    def test_readiness_closed_until_worker_and_scheduler(self):
        import time
        with patch("config.settings.Settings",return_value=self.cfg):
            client = TestClient(app)
            self.assertEqual(client.get("/health/ready").status_code,503)
            self.ops.state("heartbeat",time.time())
            self.ops.state("scheduler_heartbeat",time.time())
            self.assertEqual(client.get("/health/ready").json(),{"ready":True})
            self.ops.state("heartbeat",time.time()-120)
            self.assertEqual(client.get("/health/ready").status_code,503)

    def test_cloud_auth_and_container_limits(self):
        with patch.dict(os.environ,EDGE_CLOUD_RUNTIME="1",LOCAL_SKIP_AUTH="true",
                        EDGE_DESKTOP_PROCESS="1",APP_HOST="127.0.0.1"):
            self.assertFalse(access.local_skip_auth())
            self.assertFalse(access.desktop())
        (self.base/"memory.max").write_text(str(2**31))
        (self.base/"memory.current").write_text(str(2**30))
        self.assertEqual(cloud.memory_pressure(self.base),50)
        with patch.object(cloud,"memory_limit",return_value=2**31):
            self.assertEqual(sum(cloud.worker_slots().values()),5)

    def test_background_probe_opt_in_and_reboot(self):
        engine = PersistentTaskEngine(self.cfg)
        with patch.dict(os.environ,EDGE_PROBE_INTERVAL_MINUTES="0"),patch("modules.integration_status.integration_status") as run:
            self.assertFalse(cloud.check_integrations(self.cfg,100))
            os.environ["EDGE_PROBE_INTERVAL_MINUTES"]="15"
            self.assertTrue(cloud.check_integrations(self.cfg,100))
            self.assertFalse(cloud.check_integrations(self.cfg,999))
            engine.set_emergency_stop(True)
            self.assertFalse(cloud.check_integrations(self.cfg,1100))
            run.assert_called_once()

    def test_budget_local_only(self):
        api_quota.configure(self.cfg.db_path,1,1)
        api_quota.status(self.cfg.db_path,reserve=True)
        execute=Mock(return_value="local output")
        manager=ProviderFailoverManager(self.cfg,executor=execute)
        result=manager.execute_with_failover("hello")
        self.assertEqual(result["provider_id"],"inhouse_ollama")
        execute.assert_called_once()
        self.cfg.inhouse_llm_enabled=False
        with self.assertRaises(api_quota.BudgetExceeded):
            manager.execute_with_failover("hello")
        execute.assert_called_once()

    def test_sdk_rate_limit_shared_between_processes(self):
        class Denied(Exception):
            code=429
            response=SimpleNamespace(headers={"Retry-After":"180"})
        self.assertEqual(classify_http_or_exception(Denied()),"rate_limit")
        manager=ProviderFailoverManager(self.cfg)
        with patch.dict(gemini_limits._limits,clear=True), patch("google.genai.Client") as factory, patch("modules.provider_failover._HTTP_SESSION.post") as post:
            factory.return_value.models.generate_content.side_effect=Denied("private")
            post.return_value.status_code=200
            post.return_value.json.return_value={"choices":[{"message":{"content":"ok"}}]}
            self.assertEqual(manager.execute_with_failover("test")["provider_id"],"inhouse_ollama")
            gemini_limits._limits.clear()
            self.assertGreater(gemini_limits.remaining("cloud-test",self.cfg.gemini_model,self.cfg.db_path),170)

    def test_only_failed_child_restarted(self):
        api,worker,replacement=Mock(),Mock(),Mock()
        api.poll.return_value=None
        worker.poll.return_value=1
        replacement.poll.return_value=None
        clock=[0]
        def advance(_):
            clock[0]+=1
            if clock[0]>4:
                raise KeyboardInterrupt()
        with patch("start_hostvra.subprocess.Popen",side_effect=[api,worker,replacement]) as spawn, patch("start_hostvra.signal.signal"),patch("start_hostvra.time.sleep",side_effect=advance),patch("start_hostvra.time.monotonic",side_effect=lambda:clock[0]):
            with self.assertRaises(KeyboardInterrupt):
                start_hostvra.supervise({"api":["api"],"worker":["worker"]})
            self.assertEqual([c.args[0][0] for c in spawn.call_args_list],["api","worker","worker"])
