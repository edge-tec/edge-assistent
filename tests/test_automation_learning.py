import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from config.settings import Settings
from modules.automation_learning import run_digest, writing_context
from modules.skill_learning import remember, forget
from modules.task_engine import ParallelTaskPool
from modules.task_scheduler import PersistentTaskScheduler, compute_next_run


class AutomationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = Settings(db_path=Path(folder.name)/"test.db",dry_run=True)
        self.scheduler = PersistentTaskScheduler(self.cfg)
        self.engine = self.scheduler.task_engine

    def schedule(self, **kwargs):
        return self.scheduler.create_schedule(name="Review",schedule_type="daily",schedule_spec="08:00",
            task_type="learning_digest",instructions="Daily summary",**kwargs)

    def test_calendar(self):
        after = datetime(2027,1,31,10).timestamp()
        for kind,spec,want in [("weekly","1 09:15","2027-02-01 09:15"),
                               ("monthly","31 08:00","2027-02-28 08:00"),
                               ("cron","30 9 1 6 *","2027-06-01 09:30")]:
            actual = datetime.fromtimestamp(compute_next_run(kind,spec,after))
            self.assertEqual(actual.strftime("%Y-%m-%d %H:%M"), want)
        for kind,spec in [("daily","26:00"),("once","oops"),("interval","0"),("cron","bad")]:
            with self.assertRaises(ValueError):
                compute_next_run(kind,spec,after)

    def test_concurrent_recovery_and_digest(self):
        now=time.time()
        self.schedule(next_run_at=now-800)
        with ThreadPoolExecutor(3) as pool:
            runs=list(pool.map(self.scheduler.tick,[now]*3))
        self.assertEqual(sum(map(len,runs)),1)
        self.assertEqual(self.scheduler.list_schedules()[0]["run_count"],1)
        task=self.engine.claim_next_task("general","tester")
        pool=ParallelTaskPool(self.engine,{"learning_digest":run_digest})
        with patch("modules.task_engine.requests.post") as post:
            self.assertEqual(pool.execute_one_task(task,"tester"),"Completed")
            post.assert_not_called()
        result=json.loads(self.engine.get_task(task["task_id"])["assets_json"])
        self.assertEqual(result["active_schedules"],1)
        self.assertIn("daily_summary",self.engine.get_checkpoints(task["task_id"]))

    def test_skip_and_emergency(self):
        now=time.time()
        self.schedule(next_run_at=now-900,missed_policy="skip")
        self.engine.set_emergency_stop(True)
        self.assertFalse(self.scheduler.tick(now))
        self.assertLess(self.scheduler.list_schedules()[0]["next_run_at"],now)
        self.engine.set_emergency_stop(False)
        self.assertFalse(self.scheduler.tick(now))
        self.assertGreater(self.scheduler.list_schedules()[0]["next_run_at"],now)

    def test_approved_profile_only(self):
        remember(self.cfg.db_path,"long",[("narration","before","approved-example")],consent=True)
        self.assertEqual(writing_context(self.cfg,"nature",""),("",{}))
        self.assertNotIn("approved-example",writing_context(self.cfg,"nature","short")[0])
        self.assertIn("approved-example",writing_context(self.cfg,"nature","long")[0])
        forget(self.cfg.db_path,1)
        self.assertNotIn("approved-example",writing_context(self.cfg,"nature","long")[0])

    def test_scheduled_ai_applies_style_and_keeps_result(self):
        from worker import start_autonomous_task_pool
        from unittest.mock import Mock
        remember(self.cfg.db_path,"short",[("narration","before","approved-example")],consent=True)
        self.scheduler.create_schedule(name="Script",schedule_type="interval",schedule_spec="15",
            task_type="ai_generation", instructions="nature", queue_name="ai_generation",
            config={"learning_profile":"short"}, next_run_at=time.time()-3)
        self.scheduler.tick()
        with patch("worker.live_settings",return_value=self.cfg), patch.object(ParallelTaskPool,"start"):
            pool=start_autonomous_task_pool(Mock())
        task=pool.engine.claim_next_task("ai_generation","tester")
        with patch.object(pool.engine.failover,"execute_with_failover",
                return_value={"provider_id":"local","text":"x"*1500}) as call:
            self.assertEqual(pool.execute_one_task(task,"tester"),"Completed")
            self.assertIn("approved-example",call.call_args.kwargs["prompt"])
        result=json.loads(pool.engine.get_task(task["task_id"])["assets_json"])
        self.assertEqual(len(result["text"]),1500)
        self.assertTrue(result["learning"]["approved_examples"])

    def test_schedule_api_validation_and_routing(self):
        from api.task_api import ScheduleCreateRequest,api_create_schedule,HTTPException
        with patch("api.task_api.live_settings",return_value=self.cfg):
            request=ScheduleCreateRequest(name="topic",task_type="research",instructions="topic")
            self.assertEqual(api_create_schedule(request)["schedule"]["queue_name"],"research")
            request.schedule_spec="bad"
            with self.assertRaises(HTTPException) as error:
                api_create_schedule(request)
            self.assertEqual(error.exception.status_code,422)
