import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch,Mock

import requests
from PIL import Image
from config.settings import Settings
from modules.intelligence import Intelligence
from modules.competitor_analysis import Growth,benchmark,describe,totals,channel_selector,collect,thumbnail
from modules.youtube_research import metrics
from tests.test_youtube_research import example


def uploads(channel,now):
    return [dict(example(i),id=channel+str(i),channel=channel,channel_id=channel,
                 published=now-(i+1)*86400,observed=now,views=1000+100*i,title=f"How to use solar power {i}?") for i in range(5)]


class CompetitorTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = Settings(db_path=Path(folder.name)/"sample.db",youtube_api_key="fake",gemini_api_key="")
        self.service = Intelligence(self.cfg)
        self.now = time.time()
        self.raw = uploads("competitor",self.now)
        self.rows = [metrics(r,[]) for r in self.raw]

    def test_channel_urls(self):
        self.assertEqual(channel_selector("https://www.youtube.com/@solar/videos?view=1"),{"forHandle":"@solar"})
        self.assertEqual(channel_selector("youtube.com/@বাংলা"),{"forHandle":"@বাংলা"})
        self.assertEqual(channel_selector("youtube.com/user/Creator"),{"forUsername":"Creator"})
        with self.assertRaises(ValueError):
            channel_selector("https://youtube.com.example.org/@test")

    def test_summary(self):
        result = describe(self.rows)
        self.assertEqual(result["top"][0]["views"],1400)
        self.assertEqual(result["fastest"]["views"],1000)
        self.assertEqual(result["median_gap"],1)
        self.assertEqual(result["median_top_seconds"],120)
        self.assertEqual(result["title_patterns"]["Question"],5)
        self.assertEqual(sum(r["uploads"] for r in result["slots"]),5)

    def test_comparison(self):
        mine = [dict(r,avg_vph=1,likes=None) for r in self.rows]
        gaps = benchmark(mine,self.rows)
        self.assertTrue(gaps[0]["gap"])
        self.assertFalse(any(r["metric"]=="Engagement %" for r in gaps))
        self.assertFalse(benchmark(mine[:2],self.rows))
        self.assertFalse(benchmark([dict(r,seconds=900) for r in mine],self.rows))

    def test_comment_summary(self):
        with patch("modules.competitor_analysis.comments",side_effect=[
                ["কীভাবে সৌর বিদ্যুৎ ব্যবহার করব?", "কীভাবে সৌর বিদ্যুৎ পাব?"],None,[]]),patch(
                "modules.competitor_analysis.thumbnail",return_value=None):
            result=collect("test",self.raw)
        self.assertEqual(result["requests"],2)
        self.assertEqual(len(result["unavailable"]),1)
        self.assertTrue(result["requested"])
        self.assertNotIn("ব্যবহার করব",json.dumps(result,ensure_ascii=False))

    def test_thumbnail(self):
        data=io.BytesIO()
        Image.new("RGB",(320,180),"red").save(data,format="JPEG")
        with patch("modules.competitor_analysis.requests.get",return_value=Mock(content=data.getvalue())):
            sample=thumbnail("abcdefgh123")
            self.assertGreater(sample["saturation"],90)
            self.assertEqual(sample["contrast"],0)

    def test_patterns(self):
        from modules.competitor_analysis import thumbnail_patterns
        frame = dict(color="#ee2222",contrast=70,saturation=82,brightness=130)
        self.assertFalse(thumbnail_patterns({"one":frame}))
        result = thumbnail_patterns({"one":frame,"two":frame})
        self.assertEqual(result["Warm dominant tone"],2)
        self.assertEqual(result["High contrast"],2)
        self.assertEqual(describe(self.rows)["hours"][0]["uploads"],5)

    def test_growth_tracking(self):
        growth=Growth(self.cfg)
        self.assertIsNone(totals({"statistics":{"subscriberCount":"40","hiddenSubscriberCount":True}})["subscribers"])
        growth.record({"ch":{"views":123,"subscribers":None}},self.now-90000)
        with patch("modules.competitor_analysis._items",return_value=[dict(id="ch",statistics={"viewCount":"222","subscriberCount":"50"})]) as api:
            growth.poll()
            api.assert_not_called()
            growth.track("ch","Creator",True)
            growth.poll()
            growth.poll()
            api.assert_called_once()
            self.assertEqual([r["views"] for r in growth.series("ch")],[123,222])
            growth.track("ch","Creator",False)
            self.assertFalse(growth.monitors())

    def test_comparison_with_owner(self):
        own=uploads("owner",self.now)
        with patch("modules.intelligence.channel_uploads",side_effect=[self.raw,own]),patch(
                "modules.intelligence.collect",return_value={"requested":[]}) as fetch:
            key = self.service.compare(["@competitor"],30,"@owner",True)
        fetch.assert_called_once()
        self.assertEqual(self.service.comparisons()[key]["own_id"],"owner")
        self.assertTrue(self.service.summary()["competitor_insights"][0]["benchmarks"])

    def test_growth_failure(self):
        growth=Growth(self.cfg)
        growth.track("ch","Creator",True)
        with patch("modules.competitor_analysis._items",side_effect=requests.Timeout):
            growth.poll()
        self.assertFalse(growth.series("ch"))
        self.assertEqual(growth.monitors()["ch"]["status"],"No data")
