import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import requests
from config.settings import Settings
from modules.intelligence import words
from modules.keyword_seo import KeywordSEO, Copy, analyze, count_phrase, estimate, video_id

VIDEO="abcdefgh123"


class SEOTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Settings(db_path=Path(tmp.name)/"test.db",gemini_api_key="test",youtube_api_key="test")
        self.seo = KeywordSEO(self.cfg)
        self.rows = [dict(id=str(i),title="Solar panel tips",channel_id=str(i),subscribers=i*5000,
                          published=100,observed=86500,views=999) for i in range(5)]

    def test_language_and_word_boundaries(self):
        self.assertEqual(words("বাংলা, हिंदी! ¿Cómo?"),["বাংলা","हिंदी","cómo"])
        self.assertEqual(count_phrase("सौर ऊर्जा के लाभ","सौर ऊर्जा"),1)
        self.assertEqual(count_phrase("powerful solar, Power", "power"),1)
        self.assertEqual(count_phrase("কি কি কি","কি"),3)

    def test_analyzer(self):
        complete=analyze("Solar power","How solar power works","Solar power explained. This short introduction uses everyday experiments to show what happens when sunlight strikes the surface of a panel. Learn which materials convert light into energy and how batteries store it.")
        self.assertEqual(complete["score"],100)
        self.assertEqual(analyze("Solar","","")["score"],0)
        self.assertLess(analyze("solar","solar solar solar!!!","solar "*1001)["score"],75)

    def test_estimates(self):
        stats = estimate("solar panel",self.rows)
        self.assertEqual((stats["demand"],stats["difficulty"]),(60,80))
        self.assertIsNone(estimate("solar",self.rows[:4])["demand"])
        self.assertIsNone(estimate("solar",[dict(r,subscribers=None) for r in self.rows])["difficulty"])

    def test_explorer_cache_and_market(self):
        with patch("modules.keyword_seo._items",return_value=[{"id":{"videoId":VIDEO}}]) as lookup,patch(
                "modules.keyword_seo.video_details",return_value=(self.rows,None)):
            key=self.seo.explore("Solar","IN","Hindi")
            self.assertEqual(key,self.seo.explore("Solar","IN","Hindi"))
            lookup.assert_called_once()
            self.assertEqual(lookup.call_args.kwargs["relevanceLanguage"],"hi")
            self.assertIn("publishedAfter",lookup.call_args.kwargs)
            self.assertNotEqual(key,self.seo.explore("Solar","IN","English"))

    def test_rank_tracking(self):
        args=("Solar power","BD","Bangla",VIDEO)
        key=self.seo.add_target(*args)
        self.assertEqual(self.seo.add_target(*args),key)
        with patch("modules.keyword_seo._items",return_value=[{"id":{"videoId":i}} for i in ("other",VIDEO)]) as lookup:
            self.seo.poll()
            lookup.assert_not_called()
            self.seo.manage(key,"daily")
            self.seo.poll()
            self.seo.poll()
            lookup.assert_called_once()
            self.assertNotIn("publishedAfter",lookup.call_args.kwargs)
            self.assertEqual(lookup.call_args.kwargs["order"],"relevance")
            self.assertEqual(self.seo.positions(key)[0]["position"],2)
            lookup.return_value=[{"id":{"videoId":"other"}}]
            self.seo.check(key,manual=True)
            self.assertIsNone(self.seo.positions(key)[0]["position"])
            lookup.side_effect=requests.Timeout()
            with self.assertRaises(ValueError):
                self.seo.check(key,manual=True)
            self.assertEqual(len(self.seo.positions(key)),2)
            self.assertEqual(self.seo.targets()[0]["status"],"No data")
        self.seo.manage(key,"remove")
        self.assertFalse(self.seo.positions(key))

    def test_video_urls(self):
        for url in [VIDEO,"youtu.be/"+VIDEO,"https://youtube.com/shorts/"+VIDEO,"https://www.youtube.com/watch?v="+VIDEO+"&t=30"]:
            self.assertEqual(video_id(url),VIDEO)
        with self.assertRaises(ValueError):
            video_id("https://example.com/watch?v="+VIDEO)

    def test_generator(self):
        with patch("modules.keyword_seo.GeminiBrain") as ai:
            ai.return_value.generate_structured.return_value=Copy(titles=["A","B","C"],description="A test description",
                related=["Solar","PV"],questions=["How?","Why?"],long_tail=["solar project ideas","solar at night"])
            self.assertEqual(self.seo.generate("Solar","GB","English","school project")["titles"][0],"A")
