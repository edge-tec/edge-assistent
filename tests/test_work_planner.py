import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from config.settings import Settings
from modules.task_engine import PersistentTaskEngine, ParallelTaskPool, ReviewRequired
from modules.work_planner import submit, tick, listing, verify
from worker import start_autonomous_task_pool


class PlannerTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.cfg = Settings(db_path=Path(root.name)/"db.sqlite", dry_run=True)
        self.e = PersistentTaskEngine(self.cfg)
        self.due = time.time()+7200
        submit(self.e,"A","first goal",self.due)

    def test_priority_restart_stop(self):
        e = self.e
        submit(e,"A","first goal",self.due)
        submit(e,"B","second goal",self.due+864000)
        with e.connect() as db:
            self.assertEqual(len(listing(db)),6)
        e.set_emergency_stop(True)
        self.assertIsNone(e.claim_next_task("ai_generation","w"))
        with self.assertRaises(ValueError):
            submit(e,"C","stop",self.due)
        e.set_emergency_stop(False)
        task = e.claim_next_task("ai_generation","w",lease_sec=1)
        self.assertIn("first goal", task["instructions"])
        with e.connect() as db:
            db.execute("UPDATE autonomous_tasks SET lease_expires_at=1 WHERE task_id=?",(task["task_id"],))
        e = PersistentTaskEngine(self.cfg)
        self.assertEqual(e.self_heal_cycle()["stale_leases_recovered"],1)
        self.assertEqual(task["task_id"],e.claim_next_task("ai_generation","w2")["task_id"])

    def test_briefing(self):
        now = datetime.now().replace(hour=12).timestamp()
        tick(self.e,now)
        tick(self.e,now)
        self.assertCountEqual([r["event_type"] for r in self.e.list_notifications()],["deadline","daily_briefing"])

    def test_chain(self):
        with patch("worker.live_settings",return_value=self.cfg),patch.object(ParallelTaskPool,"start"):
            pool = start_autonomous_task_pool(Mock())
        for i in range(3):
            task = pool.engine.claim_next_task("ai_generation","worker")
            self.assertIsNone(pool.engine.claim_next_task("ai_generation","other"))
            output = f"Complete long enough writing output for step {i}"
            with patch.object(pool.engine.failover,"execute_with_failover", return_value={"text":output,"provider_id":"local"}) as call:
                self.assertEqual(pool.execute_one_task(task,"worker"),"Completed")
                if i:
                    self.assertIn(f"output for step {i-1}",call.call_args.kwargs["prompt"])
        with self.assertRaises(ReviewRequired):
            verify(output,[output])
