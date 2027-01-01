import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from config.settings import Settings
from modules.intelligence import Intelligence
from modules.niche_research import Research
from modules.niche_scoring import PROFILES, history_for, load_weights, ranking, save_weights
from modules.voice_tools import VoiceToolRegistry
from tests.test_niche import idea, rows


class ScoringTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = Settings(db_path=Path(folder.name)/"test.db", youtube_api_key="fake", gemini_api_key="fake")
        self.service = Research(self.cfg)
        with patch.object(self.service, "_ideas", return_value=[idea("Solar"), idea("Wind")]), patch(
                "modules.niche_research.sample", return_value=rows()):
            for region in ("BD", "GB", "BD"):
                self.key = self.service.run(["Solar", "Wind"], region, "Bangla", 30, refresh=True)
        self.reports = dict(self.service.history())
        self.report = self.reports[self.key]

    def test_ties_and_missing_evidence(self):
        for weights in PROFILES.values():
            scores = ranking(self.report, weights)
            self.assertEqual([s["rank"] for s in scores], [1, 1])
            self.assertEqual(scores[0]["status"], "Review evidence")
        self.report["results"][0]["points"].pop("rights")
        partial = ranking(self.report, PROFILES["Balanced"])[1]
        self.assertEqual((partial["rank"], partial["maximum"], partial["status"]), (None, 95, "Incomplete"))

    def test_history_filters_and_reweights(self):
        weights = PROFILES["Fast growth"]
        history = history_for(self.reports, self.key, " SOLAR ", weights)
        self.assertEqual([r["report"] for r in history], [1, 3])
        self.assertEqual(history[0]["score"], ranking(self.report, weights)[0]["score"])
        self.reports[1]["scoring_version"] = 1
        self.assertEqual(len(history_for(self.reports, self.key, "Solar", weights)), 1)

    def test_custom_default_and_voice(self):
        weights = dict(PROFILES["Balanced"], demand=21, opportunity=24)
        save_weights(self.service.db, weights)
        for invalid in (dict(weights, demand=22), dict(weights, demand=True, opportunity=44), {}):
            with self.assertRaises(ValueError):
                save_weights(self.service.db, invalid)
        self.assertEqual(load_weights(self.service.db), weights)
        voice = VoiceToolRegistry(self.cfg).get_niche_research()
        summary = Intelligence(self.cfg).summary()
        self.assertEqual(voice["profile"], "Custom")
        self.assertEqual(voice["results"][0]["points"], summary["opportunities"][0]["points"])
        self.assertEqual(summary["weights"], weights)

    def test_dashboard(self):
        app = AppTest.from_string(f"""
from pathlib import Path
from config.settings import Settings
from ui.intelligence import render_hub
render_hub(Settings(db_path=Path({str(self.cfg.db_path)!r}),youtube_api_key='',gemini_api_key=''),lambda *args:None)
""", default_timeout=10)
        app.session_state["hub_next"] = "AI Niche Scoring System"
        app.run()
        self.assertFalse(app.exception)
        window = next(w for w in app.selectbox if w.label == "Published within")
        self.assertEqual(window.value, 30)
        self.assertIn("15 days", window.options)
        app.selectbox(key="score_profile").select("Fast growth").run()
        self.assertFalse(app.exception)
        next(b for b in app.button if b.label.startswith("Save as default")).click().run()
        self.assertFalse(app.exception)
        self.assertEqual(load_weights(self.service.db), PROFILES["Fast growth"])

    def test_fifteen_day_window(self):
        from tests.test_youtube_research import example
        with patch.object(self.service, "_ideas", return_value=[idea("Solar")]), patch(
                "modules.niche_research.sample", return_value=rows()) as sample:
            self.service.run(["Solar"], "BD", "Bangla", 15)
            self.assertEqual(sample.call_args.args[4], 15)
        with patch("modules.youtube_research.fetch", return_value=([example()], None)) as fetch:
            result = VoiceToolRegistry(self.cfg).youtube_intelligence("Solar", 15, "BD", "Bangla")
            self.assertEqual(fetch.call_args.args[1]["days"], 15)
            self.assertEqual(result["query"]["days"], 15)
        with patch("modules.intelligence.channel_uploads", return_value=[example()]) as uploads:
            Intelligence(self.cfg).compare(["@solar"], 15)
            self.assertEqual(uploads.call_args.args[2], 15)
