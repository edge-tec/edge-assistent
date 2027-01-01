from dataclasses import replace
from pathlib import Path
import json
import subprocess
import tempfile
from unittest import TestCase
from unittest.mock import Mock

from config.settings import Settings
from modules import skill_learning as learn
from modules.script_generator import ScriptGenerator,GeneratedScript,ScriptScene
from modules.video_checks import VideoLibrary
from modules.video_skills import catalog,combine,history,restore,resolve,save,set_default,toggle
from src.ffmpeg_tools import resolve_ffmpeg


class LearningTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"studio.db"
        self.cfg=Settings(db_path=self.path,output_dir=self.path.parent/"out",dry_run=True)
        self.lib=VideoLibrary(self.cfg)

    def test_store_auto_mix_and_disable(self):
        keys=[learn.install(self.path,key) for key in ("nature","voice","tech")]
        set_default(self.path,combine(["@auto",keys[1],keys[1]]))
        self.assertEqual([s.key for s in resolve(self.cfg,"আমাজন জঙ্গল")],keys[:2])
        self.assertEqual([s.key for s in resolve(self.cfg,"python automation")],[keys[2],keys[1]])
        self.assertEqual([s.key for s in resolve(self.cfg,"voiceover")],[keys[1]])
        toggle(self.path,keys[1],False)
        self.assertNotIn(keys[1],catalog(self.path))
        self.assertEqual(len(resolve(self.cfg,"python")),1)
        toggle(self.path,keys[1],True)
        self.assertIn(keys[1],catalog(self.path))
        with self.assertRaises(ValueError):
            set_default(self.path,combine([keys[0],"explainer"]))

    def test_restores_without_destroying_history(self):
        key=learn.install(self.path,"tech")
        original=catalog(self.path)[key]
        save(self.path,replace(original,body="Updated instructions"))
        current=catalog(self.path)[key]
        restore(self.path,current,1)
        self.assertEqual([v.revision for v in history(self.path,key)],[1,2,3])
        self.assertEqual(catalog(self.path)[key].body,original.body)
        with self.assertRaises(ValueError):
            restore(self.path,current,1)

    def test_permission_format_forget_and_prompt(self):
        changes=[("Title","before","approved new style")]
        with self.assertRaises(ValueError):
            learn.remember(self.path,"short",changes)
        self.assertFalse(learn.corrections(self.path))
        for _ in range(2):
            learn.remember(self.path,"short",changes,consent=True)
        self.assertEqual(len(learn.corrections(self.path)),1)
        self.assertFalse(learn.examples(self.path,"long"))
        keys = [learn.install(self.path,s) for s in ("tech","voice")]
        set_default(self.path,combine(keys))
        brain = Mock()
        brain.generate_structured.return_value=GeneratedScript(title="My test",description="Example long description",
            hook_text="Example hook",format="short",scenes=[ScriptScene(scene_number=1,section="Hook",
            narration="Example text",visual_query="phone",fallback_query="screen")])
        script=ScriptGenerator(self.cfg,self.lib.db,brain).generate("phones")
        prompt=brain.generate_structured.call_args.kwargs["prompt"]
        self.assertIn("approved new style",prompt)
        self.assertLess(prompt.index("Show the finished"),prompt.index("everyday spoken"))
        self.assertEqual([s["key"] for s in script._skills],keys)
        learn.forget(self.path,learn.corrections(self.path)[0][0])
        self.assertFalse(learn.examples(self.path,"short"))

    def test_performance_latest_per_upload(self):
        with self.lib.db.connect() as db:
            for i in range(3):
                sha=str(i)*64
                trace=[dict(key="example",name="Example",revision=2)]
                db.execute("INSERT INTO video_assets VALUES(?,?,?,?,?)",(str(i),sha,"{}",json.dumps(dict(skills=trace)),0))
                vid=db.execute("INSERT INTO videos(platform,platform_video_id,format,topic,title,hook_text,file_path) VALUES('youtube',?,'long','test','demo',?,'test')",(i,f'Hook {i}')).lastrowid
                db.execute("INSERT INTO video_deliveries VALUES(?,?,?,?)",(vid,"owner","target",sha))
                for score in [99,40+i]:
                    db.execute("INSERT INTO analytics_snapshots(video_id,views,retention_percent) VALUES(?,100,?)",(vid,score))
        result=learn.performance(self.cfg,"long")[0]
        self.assertEqual((result["uploads"],result["views"],result["retention"]),(3,300,41))
        self.assertIn("Hook 2",learn.guidance(self.cfg,"long"))
        self.assertFalse(learn.guidance(self.cfg,"short"))

    def test_actual_reference_cuts(self):
        video=self.path.parent/"cuts.mp4"
        subprocess.run([resolve_ffmpeg(),"-v","error","-f","lavfi","-i","color=black:s=160x90:d=2",
            "-f","lavfi","-i","color=white:s=160x90:d=2","-filter_complex","[0:v][1:v]concat=n=2:v=1:a=0",
            "-c:v","libx264",str(video)],check=True)
        result=learn.editing_profile(video.read_bytes())
        self.assertEqual(result["cuts"],[2.])
        self.assertEqual(result["median"],2.)
        with self.assertRaises(ValueError):
            learn.editing_profile(b"not mp4")

    def test_narration_alignment(self):
        original=["Intro","First","Next","End"]
        self.assertEqual(learn.narration_changes(original,["New","Intro","Changed","Next"]),
                         [("3 · narration","First","Changed")])
        self.assertFalse(learn.narration_changes(original,["Intro","Split","First part","Next","End"]))

    def test_guided_narration_consent(self):
        from streamlit.testing.v1 import AppTest
        app=AppTest.from_string("""
import streamlit as st
from unittest.mock import patch
from ui.skill_studio import guided
from modules.video_skills import catalog
from modules.skill_video import Story
cfg=st.session_state.cfg
with patch("ui.skill_studio.brain") as client:
    client.return_value.generate_structured.return_value=Story(
        title="Demo",hooks=[],facts_to_check=[],narration=["Opening","Ending"])
    guided(cfg,catalog(cfg.db_path)["explainer"])
""")
        app.session_state["cfg"]=self.cfg
        app.run()
        app.text_input[0].set_value("Topic").run()
        next(b for b in app.button if b.label.startswith("বাংলা স্ক্রিপ্ট")).click().run()
        app.text_area[-1].set_value("Updated opening\nEnding").run()
        self.assertFalse(app.exception)
        self.assertTrue(next(b for b in app.button if b.label.startswith("নির্বাচিত")).disabled)
        app.checkbox[0].check().run()
        self.assertFalse(learn.corrections(self.path))
        next(b for b in app.button if b.label.startswith("নির্বাচিত")).click().run()
        self.assertFalse(app.exception)
        self.assertIn("Updated opening",learn.examples(self.path,"short"))
        self.assertFalse(learn.examples(self.path,"long"))
        app.text_input[0].set_value("Another topic").run()
        self.assertFalse(app.checkbox)
