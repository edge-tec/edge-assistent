import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch

import requests

from config.settings import Settings
from modules.youtube_research import VideoResearch,fetch,metrics,rank,duration_seconds,phrases


def example(n=1):
    return dict(id=str(n),title=f"Solar power study {n}",channel="Lab",channel_id="ch",
                published=100000,observed=136000,views=1000,subscribers=500,
                likes=10,comments=1,seconds=120)


class YouTubeResearchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = Settings(db_path=Path(folder.name)/"research.db",youtube_api_key="fake",gemini_api_key="")
        self.s = VideoResearch(self.cfg)
        self.args = ("Solar","BD","Bangla",7,"Newest")

    def test_search_window_and_channels(self):
        now = datetime(2027,1,1,tzinfo=timezone.utc)
        hit = {"id":{"videoId":"a"}}
        video = dict(id="a",snippet=dict(channelTitle="Example",title="Title",channelId="ch",
                     publishedAt="2026-12-31T12:00:00Z"),statistics={"viewCount":"1000"},
                     contentDetails={"duration":"PT2M3S"})
        calls = [[hit,hit],[video],[{"id":"ch","statistics":{"hiddenSubscriberCount":True}}]]
        with patch("modules.youtube_research._items",side_effect=calls) as request:
            rows,_ = fetch(self.cfg,dict(topic="test",language="Bangla",days=1,region="BD",order="Newest"),now.timestamp())
            params = request.call_args_list[0].kwargs
            self.assertEqual(params["publishedAfter"],"2026-12-31T00:00:00Z")
            self.assertEqual(params["order"],"date")
            self.assertEqual(params["relevanceLanguage"],"bn")
            self.assertEqual(request.call_args_list[1].kwargs["id"],"a")
            self.assertEqual(rows[0]["seconds"],123)
            self.assertIsNone(rows[0]["subscribers"])
            self.assertIsNone(rows[0]["comments"])
            self.assertEqual(duration_seconds("PT1H2M3S"),3723)

    def test_measured_rate_and_corrections(self):
        r = example()
        self.assertIsNone(metrics(r,[])["vph"])
        self.assertIsNone(metrics(r,[(136001,1100),(136000,1000)])["vph"])
        self.assertIsNone(metrics(r,[(139600,900),(136000,1000)])["vph"])
        updated = metrics(r,[(139600,1350),(136000,1000)])
        self.assertEqual(updated["vph"],350)
        self.assertEqual(updated["acceleration"],3.5)
        self.assertTrue(rank([updated])[0]["breakout"])

    def test_duration_peer_groups_and_repeated_titles(self):
        group = [metrics(example(n),[]) for n in range(5)]
        group[0]["avg_vph"] = 500
        long = dict(group[0],seconds=600)
        ranked = rank(group+[long])
        self.assertEqual(sum(v["viral"] for v in ranked),1)
        self.assertEqual(dict(phrases(group))["solar power"],5)
        self.assertIsNone(next(v for v in ranked if v["seconds"]==600)["relative"])

    def test_watchlist_opt_in_and_history(self):
        with patch("modules.youtube_research.time.time",return_value=136000),patch("modules.youtube_research.fetch",return_value=([example()],None)) as api:
            key = self.s.search(*self.args)
            self.assertEqual(self.s.search(*self.args),key)
            api.assert_called_once()
            self.s.track(example(),True)
        with patch("modules.youtube_research._items",return_value=[{"id":"1","statistics":{"viewCount":"1300"}}]) as check:
            with patch("modules.youtube_research.time.time",return_value=139600):
                self.s.poll()
                self.s.poll()
                self.assertEqual(self.s.enrich(self.s.tracked())[0]["vph"],300)
                self.assertEqual(self.s.enrich(self.s.history()[key]["rows"],136000)[0]["views"],1000)
            self.s.track(example(),False)
            self.s.poll()
            check.assert_called_once()
            self.assertFalse(self.s.tracked())

    def test_failed_api_no_false_zero(self):
        with patch("modules.youtube_research._items",side_effect=requests.Timeout):
            with self.assertRaises(ValueError):
                self.s.search(*self.args)
            self.s.track(example(),True)
            self.s.poll()
            row = self.s.enrich(self.s.tracked())[0]
            self.assertEqual(row["status"],"API error")
            self.assertEqual(row["views"],1000)
            self.assertIsNone(row["vph"])
            self.assertFalse(self.s.history())
