import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from config.settings import Settings
from modules.operations import Ops
from modules.studio_plans import Plan,Plans
from modules.video_providers import VideoBrain,ProvidersWaiting
from modules.youtube_studio_engine import StudioReview
from ui.task_reports import history


class VideoContinuity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.cfg = Settings(db_path=root/"test.db",output_dir=root/"output",dry_run=True,
                            gemini_api_key="",gemini_api_keys="")
        self.service = Plans(self.cfg)
        self.ops = self.service.ops

    def test_provider_wait_survives_restart_and_reports(self):
        jid = self.ops.enqueue_video("Demo","short")
        with patch("modules.video_providers.configured_failover_providers",return_value=[]):
            for i in range(5):
                ops = Ops(self.cfg)
                ops.process_one(lambda job: VideoBrain(self.cfg).generate_structured("demo",StudioReview))
                row = ops.jobs()[0]
                self.assertEqual(row["status"],"retry")
                self.assertEqual(row["error"],"ProvidersWaiting")
                with ops.db() as db:
                    db.execute("UPDATE ops_jobs SET due=0 WHERE id=?",(jid,))
        ops.process_one(lambda job:"finished")
        counts,rows = history(ops,"Demo","video","done")
        self.assertEqual(counts,{"done":1})
        self.assertEqual(rows[0]["tries"],6)
        with ops.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM task_events WHERE kind='provider'").fetchone()[0],5)

    def test_cache_avoids_double_charge(self):
        from modules.ai_failover import ProviderSpec
        spec = ProviderSpec("alt","alt","https://example.invalid/v1","text","fake")
        job = self.ops.enqueue("video","scene")
        answer = dict(supported=True,safe=True,original=True,issues=[],score=99)
        def run(row):
            review=VideoBrain(self.cfg).generate_structured("prompt",StudioReview)
            if row["tries"]==1:
                raise ProvidersWaiting()
            return review.model_dump_json()
        with patch("modules.video_providers.configured_failover_providers",return_value=[spec]),patch(
                "modules.video_providers.requests.post") as call:
            call.return_value.json.return_value={"choices":[{"message":{"content":json.dumps(answer)}}]}
            self.ops.process_one(run)
            with self.ops.db() as db:
                db.execute("UPDATE ops_jobs SET due=0 WHERE id=?",(job,))
            Ops(self.cfg).process_one(run)
            call.assert_called_once()
        self.assertEqual(self.ops.jobs()[0]["status"],"done")

    def test_catch_up_once_after_outage(self):
        start=1700000040
        self.service.save(Plan("demo","channel","topic",enabled=True,long="* * * * *",daily=3),start)
        self.assertEqual(self.service.tick(start+3600),3)
        self.assertEqual(self.service.tick(start+3600),0)
        self.assertEqual(min(r["due"] for r in self.service.rows()),start)
