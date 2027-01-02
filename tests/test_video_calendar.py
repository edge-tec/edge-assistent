import json
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from config.settings import Settings
from modules.media_engine import MediaEngine
from modules.script_generator import GeneratedScript,ScriptGenerator,ScriptScene
from modules.video_calendar import Calendar
from modules.video_checks import retention,similar


class CalendarTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        change = patch("modules.video_calendar.ACCOUNT_DIR",root/"credentials")
        change.start()
        self.addCleanup(change.stop)
        self.cfg = Settings(db_path=root/"test.db",output_dir=root/"output",gemini_api_key="",
                            dry_run=False,fb_page_id="",youtube_channel_id="",ai_visuals_mode="off",
                            youtube_token_file=root/"no-default",pexels_api_key="",pixabay_api_key="")
        self.calendar = Calendar(self.cfg)
        self.lib = self.calendar.library
        self.ops = self.calendar.ops
        self.video = self.cfg.output_dir/"demo.mp4"
        self.video.parent.mkdir()
        self.video.write_bytes(b"local video")
        self.check = {"version":5,"height":1920,"width":1080,"seconds":21,"frames":[1,2,3,4,5],
                      "score":90,"warnings":[],"blockers":[]}
        with patch("modules.video_checks.inspect_video",return_value=(self.check,b"cover")):
            self.info = self.lib.scan(self.video,{"stock":[{"id":"px_75"}]})
        self.lib.rights(self.info["sha"],"Owned footage")
        self.calendar.add_account("facebook","Page A","12345","fake-token")
        self.calendar.add_account("youtube","Channel B","UC12345",json.dumps({
            "client_id":"test","client_secret":"test","refresh_token":"test"}))
        self.accounts = self.calendar.accounts()

    def schedule(self,local=False):
        return self.calendar.schedule("demo.mp4",self.info["sha"],"A local test","Demo",
                                      self.accounts,time.time()+100,local)

    def test_duplicate_and_rights(self):
        other = self.video.with_name("copy.mp4")
        shutil.copyfile(self.video,other)
        self.assertEqual(self.lib.scan(other)["exact"],["demo.mp4"])
        self.assertTrue(similar(self.check,dict(self.check,frames=[1,2,3,4,123])))
        self.lib.rights(self.info["sha"],"")
        with self.assertRaises(ValueError):
            self.schedule()
        self.lib.rights(self.info["sha"],"licensed")
        self.lib.restrict("px_75","licence expired")
        with self.assertRaises(ValueError):
            self.schedule()

    def test_schedule_and_cancel(self):
        ids = self.schedule()
        self.assertEqual(len(ids),2)
        self.assertIsNone(self.ops.claim(True))
        with self.assertRaises(ValueError):
            self.schedule()
        self.calendar.manage(self.accounts[0]["key"],"disable")
        self.ops.action(ids[1],"cancel")
        self.assertTrue(all(e["status"]=="cancelled" for e in self.calendar.entries()))

    def test_due_dry_run(self):
        self.schedule(True)
        with patch("time.time",return_value=time.time()+105),patch("requests.post") as post:
            self.assertFalse(self.ops.process_one(self.calendar.publish,False))
            for _ in range(2):
                self.assertTrue(self.ops.process_one(self.calendar.publish,True))
            self.assertFalse(post.called)
        self.assertEqual([e["status"] for e in self.calendar.entries()],["done","done"])
        self.assertFalse(self.lib.db.list_videos())

    def test_simulated_account_routing(self):
        self.schedule()
        with patch("time.time",return_value=time.time()+105),patch(
                "modules.publisher.PlatformPublisher.upload_youtube",return_value="yt") as yt,patch(
                "modules.publisher.PlatformPublisher.upload_facebook",return_value="fb") as fb:
            self.ops.process_one(self.calendar.publish,True)
            self.ops.process_one(self.calendar.publish,True)
            self.assertEqual(yt.call_args.kwargs["expected_channel"],"UC12345")
            fb.assert_called_once()
        self.assertEqual({r["target"] for r in self.lib.details("demo.mp4")["published"]},{"12345","UC12345"})
        with self.assertRaises(ValueError):
            self.schedule()

    def test_file_changed_before_delivery(self):
        self.schedule()
        self.video.write_bytes(b"replacement")
        with patch("time.time",return_value=time.time()+105):
            with self.assertRaises(ValueError):
                self.calendar.publish(self.ops.claim(True))

    def test_retention_per_video(self):
        db = self.lib.db
        self.assertIsNone(retention(db,"short"))
        video = db.insert_video("youtube","test","short","topic","title","opening")
        for pct in (80,33):
            db.insert_analytics_snapshot(video,50,0,20,4,pct,0,0,0)
        stats = retention(db,"short")
        self.assertEqual(stats["percent"],33)
        brain = Mock()
        brain.generate_structured.return_value.scenes = []
        ScriptGenerator(self.cfg,db,brain).generate("demo","short")
        self.assertIn("33.0%",brain.generate_structured.call_args.kwargs["system_instruction"])

    def test_footage_ranking_and_restrictions(self):
        from modules.media_engine import StockClient
        client = StockClient(pixabay_key="fake",db_path=self.cfg.db_path)
        def hit(n,w,h,tags,duration):
            return dict(id=n,tags=tags,duration=duration,videos={"large":dict(url=str(n),width=w,height=h)})
        response = Mock(status_code=200,headers={})
        response.json.return_value = {"hits":[hit(1,1920,1080,"river",2),hit(2,1080,1920,"river",12),
            hit(3,1080,1920,"buildings",12),hit(4,1080,1920,"river",15)]}
        with patch("modules.media_engine.requests.get",return_value=response),patch.object(client,"_download") as download:
            for name in ("one","two"):
                client.fetch("river","water","portrait",self.video.with_name(name+".mp4"),duration=10,restricted={"pb_4"})
            self.assertEqual([call.args[0] for call in download.call_args_list],["2","1"])
            self.assertEqual(client.sources["one.mp4"]["id"],"pb_2")

    def test_strict_footage(self):
        from modules.media_engine import MissingVisuals
        self.cfg.footage_only = True
        self.cfg.ai_visuals_mode = "always"
        engine = MediaEngine(self.cfg,Mock(synthesize=Mock(return_value=(self.video,1))))
        engine._ai_img = Mock()
        script = GeneratedScript(title="Test render",format="short",description="Local offline example",
            hook_text="First scene",scenes=[ScriptScene(scene_number=1,section="Hook",narration="First scene",
            visual_query="forest",fallback_query="trees")])
        with patch("modules.media_engine.StockClient.fetch",return_value=None) as fetch,self.assertRaises(MissingVisuals):
            engine.render(script,self.cfg.output_dir/"strict")
        fetch.assert_called_once()
        engine._ai_img.generate_scene_image.assert_not_called()

    def test_cover_comparison(self):
        sha = self.info["sha"]
        self.lib.cover(sha,"B").write_bytes(b"other")
        with self.assertRaises(ValueError):
            self.lib.save_trial(sha,"A",20,25,30,5)
        self.lib.save_trial(sha,"B",100,4,100,7)
        self.assertEqual(self.lib.cover(sha).read_bytes(),b"other")
        self.assertEqual(self.lib.trial(sha)["clicks_b"],7)

    def test_local_source_reuse(self):
        other = self.video.with_name("new.mp4")
        other.write_bytes(b"other video")
        with patch("modules.video_checks.inspect_video",return_value=(self.check,b"image")):
            info = self.lib.scan(other,{"stock":[{"id":"px_75"}]})
        self.assertEqual(info["reused"],[{"path":"demo.mp4","clips":["px_75"]}])

    def test_estimate_and_reels(self):
        from modules.video_checks import retention_estimate
        db = self.lib.db
        self.assertIsNone(retention_estimate(db,self.info))
        for n,pct in enumerate((20,30,40,50,60)):
            vid = db.insert_video("youtube",str(n),"short","topic","title","hook")
            db.insert_analytics_snapshot(vid,200,0,40,21*pct/100,pct,0,0,0)
        self.assertEqual(retention_estimate(db,self.info)["median"],40)
        self.cfg.video_profile = "reels"
        brain = Mock()
        brain.generate_structured.return_value.scenes = []
        ScriptGenerator(self.cfg,db,brain).generate("demo","short")
        self.assertIn("Vertical Reel",brain.generate_structured.call_args.kwargs["prompt"])

    def test_render_checkpoint(self):
        script = GeneratedScript(title="Test render",format="short",description="Local offline example",
            hook_text="First scene",scenes=[ScriptScene(scene_number=n,section="Hook",narration=f"Scene {n}",
            visual_query="test",fallback_query="test") for n in (1,2)])
        calls = []
        def audio(text,stem):
            calls.append(text)
            if len(calls)==2:
                raise TimeoutError()
            path = stem.with_suffix(".wav")
            path.write_bytes(b"sound")
            return path,1
        def clip(**kwargs):
            path = kwargs["dest_mp4"]
            path.write_bytes(b"clip")
            return path
        engine = MediaEngine(self.cfg,Mock(synthesize=audio))
        with patch("modules.media_engine.StockClient.fetch",side_effect=clip),patch.object(
                engine,"_assemble_base_mp4",side_effect=TimeoutError()):
            for _ in range(2):
                with self.assertRaises(TimeoutError):
                    engine.render(script,self.cfg.output_dir/"job",require_visuals=True)
        self.assertEqual(calls,["Scene 1","Scene 2","Scene 2"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg unavailable")
    def test_postprocess_keeps_final_frames(self):
        raw = self.video.with_name("raw.mp4")
        subs = self.video.with_suffix(".srt")
        subs.write_text("1\n00:00:00,000 --> 00:00:02,000\nTest\n",encoding="utf-8")
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=320x180:rate=30",
            "-f","lavfi","-i","anullsrc","-t","2","-c:v","libx264","-c:a","aac",str(raw)],check=True)
        MediaEngine._postprocess_ffmpeg(raw,subs,"Arial",None,None,320,self.video)
        info = subprocess.check_output(["ffprobe","-v","error","-show_entries","stream=duration,codec_type",
                                        "-of","json",str(self.video)])
        times = {s["codec_type"]:float(s["duration"]) for s in json.loads(info)["streams"]}
        for stream in ("audio","video"):
            self.assertAlmostEqual(times[stream],2,delta=1/30)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg unavailable")
    def test_actual_clip(self):
        path = self.video.with_name("real.mp4")
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=320x180:rate=25",
            "-f","lavfi","-i","anullsrc","-t","1","-c:v","libx264","-c:a","aac",str(path)],check=True)
        report = self.lib.scan(path)
        self.assertTrue(self.lib.cover(report["sha"]).read_bytes().startswith(bytes([255,216])))
        self.assertLess(report["score"],80)
        self.assertTrue(report["blockers"])
