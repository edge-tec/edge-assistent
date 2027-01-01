import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from config.settings import Settings
from modules.intelligence import Intelligence, channel_rows, low_competition, keyword_rows
from modules.operations import Ops
from modules.voice_tools import VoiceToolRegistry
from modules.youtube_research import metrics
from tests.test_youtube_research import example


class IntelligenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = Settings(db_path=Path(folder.name)/"test.db",dry_run=False,youtube_api_key="fake",gemini_api_key="")
        self.service = Intelligence(self.cfg)
        self.rows = [metrics(example(n),[]) for n in range(3)]

    def test_keyword_coverage(self):
        self.rows[0]["title"]="কীভাবে কাজ করে কীভাবে কাজ করে"
        self.rows[1]["title"]="কীভাবে কাজ করে"
        self.rows[1]["channel_id"]="other"
        stats = next(v for v in keyword_rows(self.rows) if v["keyword"]=="কীভাবে কাজ করে")
        self.assertEqual((stats["videos"],stats["channels"],stats["long_tail"],stats["question"]),(2,2,True,True))
        self.assertEqual(stats["share"],66.7)

    def test_keyword_ideas(self):
        from modules.intelligence import KeywordIdea, KeywordPlan
        self.cfg.gemini_api_key="fake"
        idea = KeywordIdea(phrase="solar at night",question="Does solar work after sunset?",
                           intent="Learn about battery storage",title="After sunset")
        with patch("modules.intelligence.GeminiBrain") as ai:
            ai.return_value.generate_structured.return_value=KeywordPlan(ideas=[idea])
            result=self.service.expand("solar",{"region":"US","language":"English"},self.rows)
        self.assertEqual(result[0]["title"],"After sunset")

    def test_competitor_evidence(self):
        self.rows[0].update(subscribers=None,likes=None,comments=None)
        self.rows[1].update(subscribers=0,likes=None)
        self.rows[2].update(avg_vph=400)
        self.assertEqual(len(low_competition(self.rows)),1)
        result = channel_rows(self.rows)[0]
        self.assertEqual(result["top_multiple"],4)
        self.assertEqual(result["engagement_pct"],1.1)
        with patch("modules.intelligence.channel_uploads",side_effect=[self.rows,[],self.rows]):
            key = self.service.compare(["@one","@two","@three"],30)
        report = self.service.comparisons()[key]
        self.assertEqual(len(report["rows"]),3)
        self.assertEqual(report["failed"],["@two"])

    def test_competitor_api(self):
        with patch("modules.intelligence._items",side_effect=[
            [{"contentDetails":{"relatedPlaylists":{"uploads":"PL"}}}],
            [{"contentDetails":{"videoId":"abc"}}]]) as lookup,patch(
            "modules.intelligence.video_details",return_value=([example()],None)) as details:
            self.service.compare(["https://www.youtube.com/@sample"],90)
            self.assertEqual(lookup.call_args_list[0].kwargs["forHandle"],"@sample")
            self.assertEqual(details.call_args.args[1],["abc"])

    def test_local_queue_worker(self):
        item = dict(topic="Solar power",region="BD",language="Bangla")
        ops = Ops(self.cfg)
        job = ops.enqueue_research(item,"reels")
        self.assertEqual(ops.enqueue_research(item,"reels"),job)
        self.assertEqual(len(ops.jobs()),1)
        self.assertEqual(ops.jobs()[0]["dry"],1)
        with patch("config.settings.live_settings",return_value=self.cfg),patch("modules.gemini_client.GeminiBrain"),patch(
                "modules.script_generator.ScriptGenerator.generate") as gen,patch("main_pipeline.run_from_script",
                    return_value={"published":[],"review":[],"video_path":"local.mp4"}) as render:
            gen.return_value.model_dump_json.return_value="{}"
            ops.execute(ops.claim())
            cfg = render.call_args.args[2]
            self.assertEqual((cfg.dry_run,cfg.trend_region,cfg.content_language,cfg.video_profile),(True,"BD","Bangla","reels"))

    def test_assistant_approval(self):
        key = self.service.save("Solar power","US","English","test")
        self.assertEqual(self.service.save("Solar power","US","English","new"),key)
        tools = VoiceToolRegistry(self.cfg)
        self.assertEqual(tools.youtube_intelligence()["shortlist"][0]["topic"],"Solar power")
        req = tools.prepare_research_video(key,"long")
        self.assertEqual(req["status"],"awaiting_approval")
        self.assertFalse(Ops(self.cfg).jobs())
        self.assertTrue(tools.state.decide(req["id"],True,self.cfg)["local_only"])
        self.assertEqual(Ops(self.cfg).jobs()[0]["dry"],1)
        req = tools.prepare_research_video(key,"short")
        self.service.remove(key)
        with self.assertRaises(ValueError):
            tools.state.decide(req["id"],True,self.cfg)
