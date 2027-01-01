import io
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from config.settings import Settings
from database.db import VideoBrainDB
from modules.script_generator import ScriptGenerator
from modules.video_skills import Skill, catalog, read_pack, save, selected, set_default
from modules.skill_video import read_srt, stamp, frame_input, Shot


class SkillTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name)/"test.db"
        self.cfg = Settings(db_path=self.db, output_dir=self.db.parent/"out", dry_run=True)

    def test_all_supplied_packs(self):
        packs = catalog(self.db)
        self.assertEqual(len(packs),3)
        self.assertIn("scene-kit.md",packs["explainer"].body)
        self.assertIn("ElevenLabs",packs["documentary"].body)
        self.assertIn("MASTER PROMPT",packs["channel"].body)
        self.assertNotIn("__MACOSX",packs["channel"].body)
        with self.assertRaises(ValueError):
            set_default(self.db,"documentary")

    def test_import_is_data_only(self):
        def archive(name):
            buffer=io.BytesIO()
            with zipfile.ZipFile(buffer,"w") as z:
                z.writestr(name,"বাংলায় বলুন")
                z.writestr("run.py","never run")
            return read_pack("pack.zip",buffer.getvalue())
        self.assertNotIn("never run",archive("SKILL.md"))
        with self.assertRaises(ValueError):
            archive("../SKILL.md")
        with self.assertRaises(ValueError):
            read_pack("sample.md",b"x"*120001)

    def test_update_and_generate(self):
        pack=Skill("test","Test","Use close shots","standard")
        save(self.db,pack)
        set_default(self.db,pack.key)
        self.assertEqual(selected(self.cfg),pack)
        save(self.db,replace(pack,body="Unique rule for Bangla hooks"))
        self.assertEqual(selected(self.cfg).revision,2)
        with self.assertRaises(ValueError):
            save(self.db,pack)
        brain=Mock()
        brain.generate_structured.return_value.scenes=[]
        ScriptGenerator(self.cfg,VideoBrainDB(self.db),brain).generate("water")
        self.assertIn("Unique rule for Bangla hooks",brain.generate_structured.call_args.kwargs["prompt"])
        self.assertIsNone(selected(replace(self.cfg,video_skill="")))
        set_default(self.db,"")
        self.assertIsNone(selected(self.cfg))

    def test_cues(self):
        cues=read_srt("1\n00:00:00,000 --> 00:00:01,150\nপ্রথম দৃশ্য".encode())
        self.assertEqual(stamp(cues[0].end),"00:00:01,150")
        with self.assertRaises(ValueError):
            read_srt(b"1\n00:00:02,000 --> 00:00:01,000\ninvalid")

    def test_renderer_bounds(self):
        shot=Shot(subject="sample",angle=15,orbit=20,height=4,distance=8,target_y=1,
            objects=[dict(shape="sphere",center=[0,1,0],half_size=[1,1,1],color="#123456",motion=[0,1,0],metal=.6)])
        self.assertTrue(frame_input(shot,1080,1920,30).startswith(b"1080 1920 30"))
        shot.objects[0].center[0]=float("nan")
        with self.assertRaises(ValueError):
            frame_input(shot,1080,1920,30)
