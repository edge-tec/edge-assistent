import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from config.settings import Settings
from modules.operations import VideoReviewRequired
from modules.youtube_studio_engine import AutonomousYouTubeStudio, StudioReview


class StudioGeminiTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cfg = Settings(db_path=root/"test.db", output_dir=root/"output", dry_run=True,
                       gemini_api_key="test-only", gemini_api_keys="", ai_primary_provider="Gemini",
                       gemini_model="gemini-test")
        routes = patch("modules.video_providers.configured_failover_providers",return_value=[])
        self.providers = routes.start()
        self.addCleanup(routes.stop)
        self.engine = AutonomousYouTubeStudio(cfg)
        self.engine.reserve_ai = Mock()
        other = patch("modules.video_providers.requests.post")
        self.other = other.start()
        self.addCleanup(other.stop)
        client = patch("modules.gemini_client.genai.Client")
        self.generate = client.start().return_value.models.generate_content
        self.addCleanup(client.stop)

    def test_script_and_review_go_to_gemini(self):
        script = dict(title="বাংলা", alt_titles=[], hook="শুরু", intro="পরিচয়", sections=[
            dict(heading="আলো", narration="দেখুন", visual_query="light",
                 on_screen_text="আলো", duration_sec=5)], conclusion="শেষ", cta="মতামত",
            description="আলো নিয়ে", primary_keyword="আলো", tags=[], hashtags=[], pinned_comment="")
        review = dict(supported=True,safe=True,original=True,score=95,issues=[])
        self.generate.side_effect = [SimpleNamespace(text=json.dumps(v)) for v in (script,review)]
        self.assertEqual(self.engine._ai_json("topic","writer"),script)
        self.assertEqual(self.engine._ai_json("facts","review",schema=StudioReview),review)
        self.assertEqual(self.engine.reserve_ai.call_count,2)
        self.assertEqual(self.generate.call_args.kwargs["model"],"gemini-test")
        self.assertEqual(self.generate.call_args.kwargs["config"].temperature,0.1)
        self.other.assert_not_called()

    def test_no_request_after_budget_stop(self):
        self.engine.reserve_ai.side_effect = VideoReviewRequired("stop")
        with self.assertRaises(VideoReviewRequired):
            self.engine._ai_json("topic","writer")
        self.generate.assert_not_called()
        self.other.assert_not_called()

    def test_failure_does_not_forward_references(self):
        self.generate.side_effect = ConnectionError("offline")
        with self.assertRaises(RuntimeError):
            self.engine._ai_json("references","review",schema=StudioReview)
        self.assertEqual(self.engine.reserve_ai.call_count,self.generate.call_count)
        self.other.assert_not_called()

    def test_quota_fallback_validates_schema_and_preserves_system(self):
        from modules.ai_failover import ProviderSpec
        from modules.gemini_limits import RateLimited
        self.providers.return_value = [ProviderSpec(name,name,"https://example.invalid/v1","text","fake")
                                      for name in ("backup1","backup2")]
        self.generate.side_effect = RateLimited(120)
        review = dict(supported=True,safe=True,original=True,score=92,issues=[])
        self.other.return_value.json.side_effect = [
            {"choices":[{"message":{"content":json.dumps(x)}}]} for x in ({},review)]
        self.assertEqual(self.engine._ai_json("facts","evaluate",schema=StudioReview),review)
        self.assertEqual(self.other.call_count,2)
        self.assertEqual(self.engine.reserve_ai.call_count,3)
        self.assertIn("evaluate",self.other.call_args.kwargs["json"]["messages"][0]["content"])
