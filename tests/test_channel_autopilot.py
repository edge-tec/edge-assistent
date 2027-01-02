import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from dataclasses import replace

from config.settings import Settings
from modules import bangla_studio as bn
from modules.channel_trends import rank, WaitingForTrends
from modules.operations import VideoReviewRequired
from modules.studio_plans import Plan, Plans
from modules.youtube_studio_engine import AutonomousYouTubeStudio


class AutopilotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = Settings(db_path=self.root/"db",output_dir=self.root/"output",dry_run=True)
        self.now = 1700000040
        self.plan = Plan("id","channel","cricket, ক্রিকেট\nspace",enabled=True,long="* * * * *",
                         short="* * * * *",lead=1,minimum=480)
        self.service = Plans(self.cfg)
        self.service.save(self.plan,self.now)
        self.service.tick(self.now)

    def test_fresh_distinct_sources(self):
        a = dict(source="YouTube",title="ক্রিকেট বিশ্বকাপ ফাইনাল",at=self.now,url="https://a")
        b = dict(source="Google News",title="আজ বিশ্বকাপ ক্রিকেট",at=self.now,url="https://b")
        self.assertTrue(rank("cricket, ক্রিকেট",[a,b],self.now))
        for other in [dict(b,at=self.now-8*86400),dict(b,title="ফুটবল বিশ্বকাপ"),dict(b,source="YouTube"),
                      dict(b,title="ক্রিকেট দল"),dict(b,url=a["url"])]:
            self.assertFalse(rank("ক্রিকেট",[a,other],self.now))
        self.assertFalse(rank("AI",[dict(a,title="rain storm"),dict(b,title="rain storm")],self.now))

    @patch("modules.channel_trends.discover")
    def test_lock_across_formats_and_resume(self,discover):
        rows = self.service.rows()
        self.assertEqual({r["kind"] for r in rows},{"short","long"})
        def feed(cfg,niche,plan,kind):
            return [dict(topic=niche+" "+("Mars" if kind=="long" else "Lunar exploration"),
                         niche=niche,opportunity_score=99 if niche=="space" else 65)],{}
        discover.side_effect = feed
        for row in rows:
            chosen = self.service.research(row["job"],self.plan,row)
            self.assertEqual(chosen["niche"],"space")
            self.assertEqual(chosen,self.service.research(row["job"],self.plan,dict(row,topic=chosen["topic"])))
        self.assertEqual(discover.call_count,3)

    @patch("modules.channel_trends.discover",return_value=([],{}))
    def test_missing_trends_wait(self,discover):
        self.service.ops.process_one(self.service.produce)
        self.assertEqual(next(r for r in self.service.rows() if r["tries"])["status"],"retry")
        with self.service.ops.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM channel_focus").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM episode_research").fetchone())

    def test_bengali_corrections_and_gates(self):
        script=dict(title="গল্প",hook="কেমন আছেন?",intro="শুরু",sections=[dict(narration="বাংলা বানান")],
                    conclusion="শেষ",cta="জানান।")
        edit=dict(ready_after_corrections=True,unresolved=[],corrections=[dict(line=3,replacement="শুদ্ধ বাংলা বানান।")])
        self.assertEqual(bn.proofread(script,Mock(return_value=edit),self.root),1)
        self.assertEqual(script["sections"][0]["narration"],"শুদ্ধ বাংলা বানান।")
        with self.assertRaises(VideoReviewRequired):
            bn.proofread(script,Mock(return_value=dict(edit,unresolved=["নাম"])),self.root)
        with self.assertRaises(ValueError):
            replace(self.plan,voice="en-US-AndrewNeural").validate()

    def test_timed_bengali_subtitles(self):
        text="সূর্যের আলো। বৃষ্টির ফোঁটায় রংধনু।"
        marks=self.root/"test.words"
        marks.write_text("\n".join(json.dumps(dict(type="WordBoundary",text=w.strip("।"),offset=i*5000000,duration=4000000))
                                    for i,w in enumerate(text.split())))
        timed=bn.cues(text,marks,3,True)
        engine=AutonomousYouTubeStudio(self.cfg)
        srt,seg,method=engine._align_subtitles_with_whisper(None,[{"voice_end":3,"cues":timed}],3,self.root,False)
        self.assertEqual(method,"bengali_word_boundaries")
        self.assertEqual(seg[1]["start"],1)
        self.assertEqual(" ".join(x["text"] for x in seg),text)
        self.assertIn("সূর্যের আলো।",srt.read_text())
        with self.assertRaises(VideoReviewRequired):
            bn.cues(text.replace("আলো","আলু"),marks,3,True)
