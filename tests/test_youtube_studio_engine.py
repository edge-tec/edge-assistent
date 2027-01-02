"""Unit tests for the Autonomous AI YouTube Studio Engine (real media render, 3 PNG thumbnails, 3 Shorts MP4, auto-upload)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config.settings import Settings
from database.db import VideoBrainDB
from modules.voice_tools import VoiceToolRegistry
from modules.youtube_studio_engine import (
    AutonomousYouTubeStudio,
    PROJECT_FOLDERS,
    compute_qa_score,
    compute_topic_opportunity_score,
)


class AutonomousYouTubeStudioTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "studio.db"
        self.studio_root = self.root / "YouTube-Studio"
        self.settings = Settings(db_path=self.db_path, output_dir=self.root / "output", dry_run=True)
        self.studio = AutonomousYouTubeStudio(self.settings, studio_root=self.studio_root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_weighted_topic_and_qa_scoring(self) -> None:
        self.assertEqual(compute_topic_opportunity_score({k: 100.0 for k in (
            "audience_demand", "viral_potential", "competition_opportunity", "audience_relevance",
            "monetization_potential", "trend_growth", "evergreen_value", "production_feasibility", "footage_availability",
        )}), 100.0)
        self.assertEqual(compute_qa_score({k: 95.0 for k in (
            "script_factual_accuracy", "storytelling_retention", "footage_relevance", "video_editing_quality",
            "voiceover_quality", "audio_engineering", "subtitle_accuracy", "thumbnail_quality",
            "seo_optimization", "technical_rendering_quality",
        )}), 95.0)

    def test_full_real_media_render_thumbnails_shorts_and_16_folders(self) -> None:
        rep = self.studio.run_project(
            topic="Bangladesh Smart Real Estate Automation",
            channel_name="Edge Tech BD",
            language="Bangla",
            publishing_mode="approval_required",
            use_ai=False,
            render_media=True,
            allow_network=False,
        )
        self.assertEqual(rep["publishing_status"], "PREVIEW")
        self.assertGreaterEqual(rep["final_quality_score"], 90.0)

        pdir = Path(rep["project_dir"])
        for folder in PROJECT_FOLDERS:
            self.assertTrue((pdir / folder).is_dir(), f"Missing studio folder: {folder}")

        # Verify 3 real PNG thumbnails + selected winner + 3 RGBA Motion Graphics overlays
        for tid in ("T1", "T2", "T3"):
            self.assertTrue((pdir / "10-Thumbnails" / f"thumb_{tid}.png").is_file())
        self.assertTrue((pdir / "10-Thumbnails" / "selected_thumbnail.png").is_file())
        for mg_name in ("lower_third.png", "timeline_chart.png", "subscribe_cta.png"):
            self.assertTrue((pdir / "07-Motion-Graphics" / mg_name).is_file())

        # Verify AI video clip fallback populated 04-Footage/ with real MP4 clips
        self.assertTrue(any((pdir / "04-Footage").glob("*.mp4")))

        # Verify real voiceover, real 1080p MP4, and 3 real 9:16 Shorts MP4s
        self.assertTrue(Path(rep["voiceover_file"]).is_file())
        self.assertTrue(Path(rep["final_video_file"]).is_file())
        self.assertEqual(len(rep["short_files"]), 3)
        for sf in rep["short_files"]:
            self.assertTrue(Path(sf).is_file())

        qa_data = json.loads((pdir / "15-Quality-Reports" / "qa_report.json").read_text(encoding="utf-8"))
        self.assertTrue(qa_data["passed"])
        self.assertGreaterEqual(qa_data["overall_score"], 90.0)

    def test_silent_preview_without_channel_clearance_never_uploads(self) -> None:
        tok = self.root / "yt_token.json"
        tok.write_text("{}", encoding="utf-8")
        live_cfg = Settings(
            db_path=self.db_path,
            output_dir=self.root / "output",
            dry_run=False,
            youtube_token_file=tok,
        )
        studio = AutonomousYouTubeStudio(live_cfg, studio_root=self.studio_root)
        with patch("modules.publisher.PlatformPublisher.upload_youtube", return_value="YT_AUTO_999") as mock_up:
            rep = studio.run_project(
                topic="Auto Upload Verification",
                channel_name="Auto Channel",
                language="English",
                publishing_mode="fully_autonomous",
                use_ai=False,
                render_media=True,
                allow_network=False,
            )
        mock_up.assert_not_called()
        self.assertEqual(rep["publishing_status"], "BLOCKED")
        self.assertFalse(rep["youtube_video_id"])
        self.assertFalse(rep["published_url"])
        self.assertEqual(rep["copyright_verification_status"], "unverified")

    def test_voice_tools_register_autonomous_youtube_studio(self) -> None:
        vt = VoiceToolRegistry(self.settings, VideoBrainDB(self.db_path))
        names = {fn.__name__ for fn in vt.as_gemini_tools()}
        self.assertIn("run_autonomous_youtube_studio_project", names)
        self.assertIn("get_youtube_studio_projects_status", names)

    def test_live_topic_discovery_and_checkpoint_resume(self) -> None:
        topics = self.studio.discover_live_topics("AI Automation", region="BD", allow_network=False)
        self.assertTrue(len(topics) >= 1)
        self.assertGreater(topics[0]["opportunity_score"], 0.0)

        rep = self.studio.run_project(
            topic="",
            channel_name="Resume Test Channel",
            language="Bangla",
            publishing_mode="draft",
            use_ai=False,
            render_media=False,
            allow_network=False,
        )
        resumed = self.studio.resume_project(rep["project_id"], allow_network=False)
        self.assertEqual(resumed["channel_name"], "Resume Test Channel")
        self.assertEqual(resumed["publishing_status"], "PREVIEW")


if __name__ == "__main__":
    unittest.main()
