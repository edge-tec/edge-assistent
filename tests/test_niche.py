import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from config.settings import Settings
from modules.niche_research import Idea, Research, clean_name, measure, sample
from modules.topic_hunter import TopicHunter


def idea(name):
    return Idea(name=name, revenue=12, evergreen=8, faceless=9, rights=4,
                rationale="Original explainers", risk="Verify footage", micro_niche="Solar power",
                first_video="How solar panels work")


def rows():
    return [dict(channel_id=str(i),subscribers=500 if i<3 else 20000,age=age,
                 per_day=100 if age<15 else 50) for i,age in enumerate((2,4,8,17,20,24))]


class NicheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cfg = Settings(db_path=Path(temp.name)/"test.db",youtube_api_key="test",gemini_api_key="test")
        self.service = Research(self.cfg)

    def test_scoring(self):
        stats = measure(rows(),30)
        self.assertEqual(stats["ratio"],2)
        self.assertEqual(stats["points"]["opportunity"],10)
        self.assertEqual(stats["points"]["momentum"],10)
        self.assertFalse(measure(rows()[:2],30)["points"])
        self.assertNotIn("opportunity",measure([r|{"subscribers":None} for r in rows()],30)["points"])

    def test_shortlist_excludes_missing_evidence(self):
        from modules.niche_research import shortlist
        full = {"points":{"opportunity":12,"faceless":8}}
        partial = {"points":{"faceless":10}}
        self.assertEqual(shortlist([full,partial],["Small-channel opportunity","Faceless"]),[full])
        self.assertEqual(shortlist([full,partial],["Evergreen"]),[])

    def test_sample_filter_and_hidden_counts(self):
        now = datetime.now(timezone.utc)
        video = dict(id="v",snippet=dict(title="Video",channelTitle="Creator",channelId="c",
                     publishedAt=(now-timedelta(days=2)).isoformat()),statistics={"viewCount":"500"})
        responses = [[{"id":{"videoId":"v"}}],[video],[{"id":"c","statistics":{"hiddenSubscriberCount":True}}]]
        with patch("modules.niche_research._items",side_effect=responses) as get:
            result = sample("test","Solar","BD","Bangla",30,now)
            params = get.call_args_list[0].kwargs
            self.assertEqual((params["regionCode"],params["relevanceLanguage"]),("BD","bn"))
            self.assertEqual(result[0]["per_day"],250)
            self.assertIsNone(result[0]["subscribers"])

    def test_discovery_cache_and_refresh(self):
        with patch.object(self.service,"_ideas",return_value=[idea("Solar"),idea("Wind")]), patch(
                "modules.niche_research.sample",return_value=rows()) as fetch:
            args = (["Energy"],"GB","English",30,True)
            key = self.service.run(*args)
            self.assertEqual(self.service.run(*args),key)
            self.assertEqual(fetch.call_count,2)
            self.assertNotEqual(self.service.run(*args,refresh=True),key)
            self.assertEqual(self.service.history()[0][1]["results"][0]["maximum"],100)

    def test_api_failure_is_not_zero_demand(self):
        with patch.object(self.service,"_ideas",return_value=[idea("Solar")]), patch(
                "modules.niche_research.sample",side_effect=requests.Timeout):
            self.service.run(["Solar"],"IN","English",7)
            report = self.service.history()[0][1]
            self.assertTrue(report["notes"])
            self.assertEqual(report["results"][0]["maximum"],40)
            self.assertIsNone(report["results"][0]["median_daily"])

    def test_no_keys_or_bad_input(self):
        self.cfg.youtube_api_key = self.cfg.gemini_api_key = ""
        for invalid in ["<script>","x\nDRY_RUN=false","$SECRET","bad#name"]:
            with self.assertRaises(ValueError):
                clean_name(invalid)
        with self.assertRaises(ValueError):
            self.service.run(["Solar"],"BD","Bangla",30)
        self.assertFalse(self.service.history())

    def test_hunter_applies_market(self):
        self.cfg.trend_region = "BD"
        self.cfg.content_language = "Bangla"
        response = Mock()
        response.json.return_value = {"items":[{"snippet":{"title":"Solar"}}]}
        with patch("modules.topic_hunter.requests.get",return_value=response) as fetch:
            self.assertEqual(TopicHunter(self.cfg,self.service.db,Mock())._fetch_youtube_niche_trends(),["Solar"])
            params = fetch.call_args.kwargs["params"]
            self.assertIn("publishedAfter",params)
            self.assertEqual(params["relevanceLanguage"],"bn")
