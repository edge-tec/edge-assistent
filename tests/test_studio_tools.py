"""Offline regressions for the Video Studio controls."""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch,Mock
from config.settings import Settings
from modules.studio_tools import ctr_range,encode,preflight,repeated,rights_flags
from modules.video_skills import Skill,save,selected,set_default
from src.subtitles import generate_srt,generate_viral_ass,speech_marks


class StudioTools(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_bangla_alignment_and_invalid_timing_fallback(self):
        audio = self.root/"voice.mp3"
        asset = SimpleNamespace(scene=SimpleNamespace(narration="প্রথম কথা"),audio_path=audio,audio_duration=2)
        marks = Path(str(audio)+".words")
        marks.write_text("\n".join(json.dumps(dict(type="WordBoundary",offset=t,duration=3000000))
                                    for t in [1000000,13500000]))
        srt = generate_srt([asset,asset],self.root/"test.srt",max_chars_per_cue=5).read_text()
        self.assertIn("00:00:01,350 --> 00:00:01,650",srt)
        self.assertIn("00:00:02,100 --> 00:00:02,400",srt)
        ass = generate_viral_ass([asset],self.root/"test.ass",1080,1920).read_text()
        self.assertIn("0:00:01.35,0:00:01.65",ass)
        marks.write_text("broken")
        self.assertFalse(speech_marks(asset))
        self.assertIn("প্রথম কথা",generate_srt([asset],self.root/"fallback.srt").read_text())

    def test_relevance_and_auto_skill(self):
        cfg = Settings(db_path=self.root/"db.sqlite")
        set_default(cfg.db_path,"@auto")
        self.assertEqual(selected(cfg,"বাংলা ডকুমেন্টারি").name,"Documentary")
        save(cfg.db_path,Skill("custom","জঙ্গল","প্রকৃতি ও বন","standard"))
        self.assertEqual(selected(cfg,"জঙ্গল নিয়ে তথ্যচিত্র").key,"custom")
        self.assertIsNone(selected(cfg,"unrelated"))
        scenes = [SimpleNamespace(narration="একই বক্তব্য",scene_number=i,visual_query="blue river") for i in (1,2)]
        self.assertTrue(any("পুনরাবৃত্তি" in item for item in preflight(scenes,"short")["notes"]))

    def test_duplicates_and_permissions(self):
        self.assertTrue(repeated(["22"*144]*3,[["24"*144]*3]))
        self.assertFalse(repeated(["22"*144]*3,[["99"*144]*3]))
        self.assertTrue(rights_flags([dict(id="1",provider="Pixabay",page="https://pixabay.com.example/a")]))
        self.assertTrue(rights_flags([dict(id="2",provider="Openverse",page="https://example.test",license="by-nc")]))
        self.assertFalse(rights_flags([dict(id="3",provider="Pexels",page="https://www.pexels.com/video/3")]))

    def test_ctr_uncertainty(self):
        self.assertIsNone(ctr_range(0,0))
        self.assertLess(ctr_range(10,1)[0],ctr_range(10,0)[1])
        self.assertGreater(ctr_range(10000,500)[0],ctr_range(10000,200)[1])

    def test_cpu_retry(self):
        cmd = ["ffmpeg","-y","-c:v","libx264","-preset","fast","-crf","20","out.mp4"]
        with patch("modules.studio_tools.hardware",return_value=True), patch("subprocess.run",
                side_effect=[Mock(returncode=1),Mock(returncode=0)]) as runner:
            self.assertEqual(encode(cmd).returncode,0)
            self.assertIn("h264_videotoolbox",runner.call_args_list[0].args[0])
            self.assertEqual(runner.call_args.args[0],cmd)
