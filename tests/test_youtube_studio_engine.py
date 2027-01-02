"""Unit tests for the Autonomous AI YouTube Studio Engine (24-stage workflow, 16-folder workspace, >=90/100 QA gate)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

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
        root = Path(self._tmp.name)
        self.db_path = root / "studio.db"
        self.studio_root = root / "YouTube-Studio"
        self.settings = Settings(db_path=self.db_path, output_dir=root / "output")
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

    def test_full_autonomous_project_creates_all_16_folders_and_deliverables(self) -> None:
        rep = self.studio.run_project(
            topic="Bangladesh Smart Real Estate Automation",
            channel_name="Edge Tech BD",
            language="Bangla",
            publishing_mode="approval_required",
            use_ai=False,
        )
        self.assertEqual(rep["publishing_status"], "READY_TO_PUBLISH")
        self.assertGreaterEqual(rep["final_quality_score"], 90.0)
        self.assertEqual(rep["shorts_generated"], 3)

        pdir = Path(rep["project_dir"])
        for folder in PROJECT_FOLDERS:
            self.assertTrue((pdir / folder).is_dir(), f"Missing studio folder: {folder}")

        required_files = [
            "01-Research/research.json",
            "01-Research/sources.json",
            "02-Script/script.txt",
            "02-Script/script.md",
            "02-Script/narration.txt",
            "03-Storyboard/storyboard.json",
            "03-Storyboard/scene_breakdown.json",
            "04-Footage/footage_manifest.json",
            "08-Subtitles/subtitles.srt",
            "08-Subtitles/subtitles.vtt",
            "08-Subtitles/subtitles.json",
            "10-Thumbnails/thumbnail_concepts.json",
            "12-Shorts/shorts_plan.json",
            "13-SEO-Metadata/seo_metadata.json",
            "14-Copyright-Licenses/licenses.json",
            "15-Quality-Reports/qa_report.json",
            "16-Publishing-Reports/final_production_report.json",
        ]
        for rel in required_files:
            fp = pdir / rel
            self.assertTrue(fp.is_file(), f"Missing required deliverable: {rel}")

        qa_data = json.loads((pdir / "15-Quality-Reports" / "qa_report.json").read_text(encoding="utf-8"))
        self.assertTrue(qa_data["passed"])
        self.assertGreaterEqual(qa_data["overall_score"], 90.0)

    def test_voice_tools_register_autonomous_youtube_studio(self) -> None:
        vt = VoiceToolRegistry(self.settings, VideoBrainDB(self.db_path))
        names = {fn.__name__ for fn in vt.as_gemini_tools()}
        self.assertIn("run_autonomous_youtube_studio_project", names)
        self.assertIn("get_youtube_studio_projects_status", names)


if __name__ == "__main__":
    unittest.main()
