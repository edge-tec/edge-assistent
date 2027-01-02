"""Isolated queue and actual Studio encoder recovery tests, without live credentials."""
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from config.settings import Settings
from modules.task_engine import PersistentTaskEngine, ParallelTaskPool
from modules.youtube_studio_engine import AutonomousYouTubeStudio
from modules.video_checks import inspect_video


class DurableTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = Settings(db_path=self.root/"main.db",output_dir=self.root/"out",dry_run=True)
        self.engine = PersistentTaskEngine(self.cfg)

    def test_fenced_worker_cannot_commit_after_pause_resume(self):
        engine = self.engine
        tid = engine.create_task("general","pause race")["task_id"]
        task = engine.claim_next_task("general","worker")
        started, finish = threading.Event(), threading.Event()
        def stale(task, eng):
            started.set()
            finish.wait(5)
            eng.save_checkpoint(tid,"wrong",{"old":True})
            return {"assets":{"stale":True}}
        pool = ParallelTaskPool(engine,{"general":stale})
        thread = threading.Thread(target=pool.execute_one_task,args=(task,"worker"))
        thread.start()
        try:
            self.assertTrue(started.wait(5))
            engine.control_task(tid,"pause")
            engine.control_task(tid,"resume")
            replacement = engine.claim_next_task("general","worker")
            self.assertGreater(replacement["generation"], task["generation"])
        finally:
            finish.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(engine.get_checkpoints(tid),{})
        self.assertEqual(engine.get_task(tid)["status"],"Running")

    def test_dependency_starvation_and_terminal_control(self):
        e = self.engine
        dep = e.create_task("research","parent",queue_name="research")["task_id"]
        for i in range(28):
            e.create_task("general",str(i),dependencies=[dep],priority=99)
        tid = e.create_task("general","independent")["task_id"]
        self.assertEqual(e.claim_next_task("general","w")["task_id"],tid)
        e.control_task(tid,"cancel")
        self.assertEqual(e.control_task(tid,"retry")["status"],"Cancelled")
        with self.assertRaises(ValueError):
            e.create_task("general","bad",dependencies=["absent"])

    def test_expired_lease_cannot_revive(self):
        e = self.engine
        tid = e.create_task("general","restart")["task_id"]
        task = e.claim_next_task("general","same",lease_sec=-1)
        restarted = PersistentTaskEngine(self.cfg)
        restarted.self_heal_cycle()
        restarted.claim_next_task("general","same")
        self.assertFalse(e.renew_lease(tid,"same",generation=task["generation"]))

    def test_empty_handler_result_requires_review(self):
        e = self.engine
        e.create_task("general","bad output")
        task = e.claim_next_task("general","w")
        pool = ParallelTaskPool(e,{"general":lambda *args: {}})
        self.assertEqual(pool.execute_one_task(task,"w"),"Paused")

    def test_stale_heartbeat_filtered(self):
        e = self.engine
        e.record_worker_heartbeat("gone","general","idle")
        with e.connect() as db:
            db.execute("UPDATE worker_heartbeats SET last_beat_at=1")
        self.assertEqual(e.dashboard_summary()["workers"],[])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"requires FFmpeg")
    def test_crash_after_three_of_four_scenes_then_repair_corruption(self):
        folder = self.root
        voice = folder/"signal.wav"
        frame = folder/"source.png"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=640x360","-frames:v","1",str(frame)],check=True)
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","sine=duration=6",str(voice)],check=True)
        child = """
import sys,os
from pathlib import Path
from modules.youtube_studio_engine import AutonomousYouTubeStudio
root=Path(sys.argv[1])
studio=object.__new__(AutonomousYouTubeStudio)
original=studio._scene_segment
def crash(*args):
    result=original(*args)
    if args[3]==2:
        os._exit(75)
    return result
studio._scene_segment=crash
studio._render_final_video([root/'source.png']*4,root/'signal.wav',root/'source.png',root/'final.mp4',6)
"""
        proc = subprocess.run([sys.executable,"-c",child,str(folder)],timeout=60)
        self.assertEqual(proc.returncode,75)
        files = sorted((folder/"segments").glob("*.mp4"))
        stamps = [f.stat().st_mtime_ns for f in files]
        self.assertEqual(len(stamps),3)
        studio = AutonomousYouTubeStudio(self.cfg)
        final = folder/"final.mp4"
        ok,dur = studio._render_final_video([frame]*4,voice,frame,final,6)
        self.assertTrue(ok)
        self.assertAlmostEqual(dur,6,delta=.2)
        self.assertEqual(stamps,[f.stat().st_mtime_ns for f in files])
        self.assertIsNotNone(inspect_video(final)[0]["audio_db"])
        files[0].write_bytes(b"corrupt")
        studio._scene_segment("ffmpeg",frame,folder/"segments",0,1.7)
        self.assertGreater(files[0].stat().st_size,1024)

    def test_atomic_workflow(self):
        e = self.engine
        plan = {"script":{"task_type":"ai_generation","instructions":"outline","dependencies":["facts"]},
                "facts":{"task_type":"research","instructions":"rivers"}}
        ids = e.submit_workflow("one",plan)
        self.assertEqual(ids,e.submit_workflow("one",plan))
        self.assertIsNone(e.claim_next_task("ai_generation","worker"))
        e.control_task(ids["facts"],"cancel")
        self.assertIsNone(e.claim_next_task("ai_generation","worker"))
        self.assertEqual(e.get_task(ids["script"])["status"],"Paused")
        plan["script"]["instructions"]=" "
        with self.assertRaises(ValueError):
            e.submit_workflow("two",plan)
        plan["facts"]["dependencies"]=["script"]
        with self.assertRaises(ValueError):
            e.submit_workflow("three",plan)
        self.assertEqual(len(e.list_tasks()),2)

    @unittest.skipUnless(all(shutil.which(t) for t in ("ffmpeg","ffprobe","espeak-ng")), "requires local media tools")
    def test_studio_task_with_local_voice_and_offline_sources(self):
        from modules.render_recovery import run_recoverable_video_task
        from modules.youtube_studio_engine import StudioScript
        from PIL import Image
        import random
        self.cfg.pexels_api_key = self.cfg.pixabay_api_key = ""
        self.cfg.footage_only = False  # This offline fixture explicitly exercises the photo option.
        self.cfg.tts_voice = "espeak-ng:en"
        self.cfg.openai_api_key = "offline-only"
        self.cfg.groq_api_key = "offline-only"
        self.cfg.ai_provider_priority = "openai,groq"
        e = self.engine
        e.create_task("video_production","Rivers",queue_name="rendering",config={"language":"English"})
        task = e.claim_next_task("rendering","studio")
        script = StudioScript(title="Where rivers start",alt_titles=[],hook="Where do rivers start?",
            intro="Look at the mountains.",sections=[dict(heading="Water",narration="Rain feeds the streams.",
            visual_query="river source",on_screen_text="Rain",duration_sec=3)],
            conclusion="Streams join together.",cta="Follow the water.",description="How rivers start.",
            primary_keyword="river",tags=["river"],hashtags=[],pinned_comment="")
        calls = []
        def invoke(spec, prompt, system):
            from modules.provider_failover import ProviderFailureError
            calls.append(spec.id)
            if len(calls)==1:
                raise ProviderFailureError(spec.id,"credits_exhausted","test quota",status_code=402)
            return script.model_dump_json()
        e.failover._custom_executor = invoke
        def photo(query, fallback, orientation, dest, **kwargs):
            Image.frombytes("RGB",(320,180),random.Random(query).randbytes(320*180*3)).save(dest)
            return dest,{"provider":"offline","id":query}
        pool = ParallelTaskPool(e,{"video_production":run_recoverable_video_task})
        with patch("config.settings.live_settings",return_value=self.cfg), \
             patch.object(AutonomousYouTubeStudio,"discover_live_topics",return_value=[{"criteria_scores":{}}]), \
             patch("modules.free_media.FreeMediaClient.fetch_photo",side_effect=photo), \
             patch("requests.sessions.Session.request",side_effect=AssertionError("unexpected network")):
            result = pool.execute_one_task(task,"studio")
        row = e.get_task(task["task_id"])
        self.assertEqual(result,"Completed",(row["current_stage"],row["last_error"]))
        self.assertEqual(len(set(calls)),2)
        self.assertIn("validated_draft",e.get_checkpoints(task["task_id"]))
        self.assertTrue(Path(row["output_path"]).is_file())

    def test_renewal_during_busy_handler(self):
        e = self.engine
        tid = e.create_task("general","busy")["task_id"]
        task = e.claim_next_task("general","busy")
        renewed = threading.Event()
        original = e.renew_lease
        def renewal(*args, **kwargs):
            ok = original(*args, **kwargs)
            if ok and threading.current_thread() is not threading.main_thread():
                renewed.set()
            return ok
        def busy(task, engine):
            if not renewed.wait(3):
                raise TimeoutError()
            return {"assets":{"ok":True}}
        pool = ParallelTaskPool(e,{"general":busy})
        pool.heartbeat_interval = .03
        with patch.object(e,"renew_lease",side_effect=renewal):
            self.assertEqual(pool.execute_one_task(task,"busy"),"Completed")
        self.assertEqual(e.get_task(tid)["lease_expires_at"],0)
