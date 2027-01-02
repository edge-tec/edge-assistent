from dataclasses import replace
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from config.settings import Settings
from modules.studio_plans import Plan, Plans, VideoReviewRequired, choose
from modules.youtube_studio_engine import AutonomousYouTubeStudio


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.token = self.root/"token"
        self.token.write_text("{}")
        self.cfg = Settings(db_path=self.root/"test.db",output_dir=self.root/"output",dry_run=False,
                            youtube_channel_id="target",youtube_token_file=self.token)
        self.service = Plans(self.cfg)
        self.plan = Plan("target","name","science",enabled=True,long="* * * * *",lead=2,daily=1)
        self.now = 1700000040

    def test_tick_and_edit(self):
        s = self.service
        s.save(self.plan,self.now)
        self.assertEqual(s.tick(self.now),1)
        self.assertEqual(s.tick(self.now),0)
        self.assertEqual(s.rows()[0]["dry"],1)
        s.save(replace(self.plan,niche="space"),self.now+1)
        self.assertEqual(s.tick(self.now+1),1)
        self.assertEqual(sum(x["status"]=="queued" for x in s.rows()),1)
        s.halt(True)
        self.assertEqual(s.tick(self.now+86400),0)
        s.halt(False)
        self.assertEqual(s.tick(self.now+86400),1)

    def test_limits(self):
        s = self.service
        s.save(self.plan,self.now)
        s.tick(self.now)
        jid = s.rows()[0]["job"]
        s.reserve_ai(jid,1)
        with self.assertRaises(VideoReviewRequired):
            s.reserve_ai(jid,1)
        with self.assertRaises(VideoReviewRequired):
            choose([{"topic":"Science news!"}],["science news"])
        self.assertFalse(self.plan.approved([{"provider":"unknown"}]))
        with self.assertRaises(ValueError):
            s.save(replace(self.plan,publish=True))

    def prepare(self):
        s = self.service
        plan = replace(self.plan,publish=True,approved_urls="https://example.org",evidence="reference")
        s.save(plan,self.now)
        s.tick(self.now)
        project = "verification"
        file = self.root/"final.mp4"
        file.write_bytes(b"mock")
        for name in ("10-Thumbnails/selected_thumbnail.png","08-Subtitles/subtitles.srt"):
            path = self.root/name
            path.parent.mkdir()
            path.write_bytes(b"fixture")
        (self.root/"16-Publishing-Reports").mkdir()
        (self.root/"13-SEO-Metadata").mkdir()
        (self.root/"13-SEO-Metadata"/"seo_metadata.json").write_text(json.dumps(dict(
            primary_title="Test video",description="example",tags=[],hashtags=[])))
        AutonomousYouTubeStudio(self.cfg)
        with s.ops.db() as db:
            db.execute("INSERT INTO yt_studio_projects(project_id,channel_name) VALUES(?,?)",(project,"name"))
        report = dict(project_id=project,publishing_status="READY_TO_PUBLISH",final_video_file=str(file),
                      project_dir=str(self.root))
        with patch.object(AutonomousYouTubeStudio,"run_project",return_value=report), patch(
                "modules.studio_plans.inspect_video",return_value=({"seconds":80,"score":95,"blockers":[]},None)):
            s.ops.process_one(s.produce)
        self.assertEqual(s.rows()[0]["state"],"READY")
        yt = MagicMock()
        yt.videos.return_value.insert.return_value.execute.return_value={"id":"remote"}
        s.client = MagicMock(return_value=yt)
        return yt

    def test_verification_without_reupload(self):
        yt = self.prepare()
        query = yt.videos.return_value.list.return_value.execute
        query.side_effect = [{"items":[]},{"items":[{"id":"remote","snippet":{"channelId":"target"},
                    "status":{"privacyStatus":"public","uploadStatus":"processed"}}]}]
        s = self.service
        s.halt(True)
        s.dispatch(self.now)
        s.client.assert_not_called()
        s.halt(False)
        s.dispatch(self.now)
        self.assertEqual(s.rows()[0]["state"],"VERIFYING")
        s.dispatch(self.now+61)
        self.assertEqual(s.rows()[0]["state"],"PUBLISHED")
        yt.videos.return_value.insert.assert_called_once()

    def test_uncertain_insert_does_not_retry(self):
        yt = self.prepare()
        yt.videos.return_value.insert.return_value.execute.side_effect = TimeoutError
        self.service.dispatch(self.now)
        self.service.dispatch(self.now+61)
        self.assertEqual(self.service.rows()[0]["state"],"REVIEW")
        yt.videos.return_value.insert.assert_called_once()

    def test_changed_media_blocks_insert(self):
        yt = self.prepare()
        (self.root/"final.mp4").write_bytes(b"changed")
        self.service.dispatch(self.now)
        yt.videos.return_value.insert.assert_not_called()
        self.assertEqual(self.service.rows()[0]["state"],"REVIEW")
