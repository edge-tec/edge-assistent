"""Mandatory 17-Scenario Fault-Injection & Integration Test Suite for the Autonomous Task Execution, Multi-API Failover & Self-Healing System."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from config.settings import Settings
from modules.provider_failover import (
    AllProvidersUnavailableError,
    ProviderFailoverManager,
    ProviderFailureError,
)
from modules.render_recovery import (
    SegmentRenderRecoveryEngine,
    VIDEO_PROJECT_SUBDIRS,
    probe_media_integrity,
)
from tests.render_fixture import run_recoverable_video_task
from modules.task_engine import (
    ParallelTaskPool,
    PersistentTaskEngine,
    SystemResourceMonitor,
)


class AutonomousFaultInjection17Tests(unittest.TestCase):
    """Real fault-injection verification of all 17 required resilience scenarios."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "fault_test.db"
        self.out_dir = self.root / "output"
        self.videos_root = self.root / "videos"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.settings = Settings(
            db_path=self.db_path,
            output_dir=self.out_dir,
            dry_run=True,
            ai_primary_provider="openai",
            ai_provider_priority="openai,groq,inhouse_ollama",
            openai_api_key="sk-test-openai",
            groq_api_key="gsk-test-groq",
            inhouse_llm_enabled=True,
            inhouse_llm_url="http://127.0.0.1:11434/v1",
            inhouse_llm_model="qwen2.5:3b",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # 1. AI credits run out during script generation
    def test_01_ai_credits_exhausted_switches_provider_and_completes(self) -> None:
        calls: list[str] = []

        def fake_exec(spec, prompt, sys_inst):
            calls.append(spec.id)
            if spec.id == "openai":
                raise ProviderFailureError("openai", "credits_exhausted", "402 insufficient credit balance", status_code=402)
            return "Scene 1: Recovered script via Groq.\nScene 2: Details."

        failover = ProviderFailoverManager(self.settings, executor=fake_exec)
        eng = PersistentTaskEngine(self.settings, failover_manager=failover)
        task = eng.create_task("video_production", "Credits Failover Doc", queue_name="rendering", config={"segment_count": 2})
        res = run_recoverable_video_task(task, eng, videos_root=self.videos_root)

        self.assertEqual(calls, ["openai", "groq"])
        self.assertEqual(res["script_info"]["provider"], "groq")
        self.assertTrue(probe_media_integrity(Path(res["output_path"]))["valid"])
        snap = failover.get_dashboard_snapshot()
        self.assertTrue(any(e["from_provider"] == "openai" and e["to_provider"] == "groq" for e in snap["failover_history"]))

    # 2. Primary API disconnects during video generation
    def test_02_primary_api_disconnect_fails_over_mid_generation(self) -> None:
        def fake_exec(spec, prompt, sys_inst):
            if spec.id == "openai":
                raise ConnectionError("Primary API connection reset by peer")
            return "Scene 1: Backup API script."

        failover = ProviderFailoverManager(self.settings, executor=fake_exec)
        eng = PersistentTaskEngine(self.settings, failover_manager=failover)
        task = eng.create_task("video_production", "Disconnect Failover", queue_name="rendering", config={"segment_count": 2})
        res = run_recoverable_video_task(task, eng, videos_root=self.videos_root)
        self.assertEqual(res["script_info"]["provider"], "groq")

    # 3. Video rendering crashes at 75% completion (segment 4 of 4) -> reuses segments 1..3!
    def test_03_video_render_crash_at_75_percent_reuses_valid_segments(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        task = eng.create_task(
            "video_production", "Crash At 75", queue_name="rendering",
            config={"use_ai_failover": False, "segment_count": 4},
        )
        crash_once = {"did_crash": False}

        def crashing_runner(seg_idx, seg_path, enc):
            if seg_idx == 4 and not crash_once["did_crash"]:
                crash_once["did_crash"] = True
                raise RuntimeError("Simulated FFmpeg crash at 75% (segment 4/4)")
            return True  # triggers real FFmpeg render for valid segment

        r1 = SegmentRenderRecoveryEngine(segment_runner=crashing_runner)
        with self.assertRaises(RuntimeError):
            run_recoverable_video_task(task, eng, videos_root=self.videos_root, render_engine=r1)

        # Resume with clean renderer: MUST reuse segments 1, 2, 3 and render ONLY segment 4!
        r2 = SegmentRenderRecoveryEngine()
        res = run_recoverable_video_task(task, eng, videos_root=self.videos_root, render_engine=r2)
        self.assertEqual(r2.reused_segments, [1, 2, 3])
        self.assertEqual(r2.rendered_segments, [4])
        self.assertTrue(probe_media_integrity(Path(res["output_path"]))["valid"])
        pdir = Path(res["project_dir"])
        for sub in VIDEO_PROJECT_SUBDIRS:
            self.assertTrue((pdir / sub).is_dir())

    # 4. Server restarts during an active task -> stale lease recovered & resumes from checkpoint
    def test_04_server_restart_recovers_active_task_from_checkpoint(self) -> None:
        eng1 = PersistentTaskEngine(self.settings)
        task = eng1.create_task("ai_generation", "Survive Restart", queue_name="ai_generation")
        eng1.save_checkpoint(task["task_id"], "stage_1_done", {"preserved": True})
        # Simulate task actively running on a worker that vanished during server reboot (expired lease)
        with eng1.connect() as conn:
            conn.execute(
                "UPDATE autonomous_tasks SET status='Running', worker_id='dead-srv-1', lease_expires_at=? WHERE task_id=?",
                (time.time() - 30.0, task["task_id"]),
            )

        # New engine instance after server reboot
        eng2 = PersistentTaskEngine(self.settings)
        healed = eng2.self_heal_cycle()
        self.assertEqual(healed["stale_leases_recovered"], 1)
        recovered = eng2.get_task(task["task_id"])
        self.assertEqual(recovered["status"], "Recovering")
        self.assertIn("stage_1_done", eng2.get_checkpoints(task["task_id"]))

    # 5. Internet connection interrupted -> retry backoff -> completes when internet restored
    def test_05_internet_interruption_retries_and_succeeds_after_restore(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        task = eng.create_task("research", "Network Flaky Research", queue_name="research")
        net_state = {"online": False}

        def flaky_handler(t, e):
            if not net_state["online"]:
                raise ConnectionError("Temporary internet outage")
            return {"output_path": "", "assets": {"done": True}}

        pool = ParallelTaskPool(eng, {"research": flaky_handler}, backoff_base_sec=0.05)
        claimed1 = eng.claim_next_task("research", "w-1")
        st1 = pool.execute_one_task(claimed1, "w-1")
        self.assertEqual(st1, "Retrying")

        net_state["online"] = True
        time.sleep(0.45)
        claimed2 = eng.claim_next_task("research", "w-1")
        self.assertIsNotNone(claimed2)
        st2 = pool.execute_one_task(claimed2, "w-1")
        self.assertEqual(st2, "Completed")

    # 6. Multiple videos requested simultaneously -> accepted immediately & completed in parallel
    def test_06_multiple_videos_requested_simultaneously(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        t1 = eng.create_task("video_production", "Video Alpha", queue_name="rendering", config={"use_ai_failover": False, "segment_count": 2})
        t2 = eng.create_task("video_production", "Video Beta", queue_name="rendering", config={"use_ai_failover": False, "segment_count": 2})
        self.assertNotEqual(t1["task_id"], t2["task_id"])
        pool = ParallelTaskPool(
            eng,
            {"video_production": lambda t, e: run_recoverable_video_task(t, e, videos_root=self.videos_root)},
            poll_interval_sec=0.05,
        )
        pool.start(queue_workers={"rendering": 2})
        try:
            deadline = time.time() + 25.0
            while time.time() < deadline:
                s1 = eng.get_task(t1["task_id"])["status"]
                s2 = eng.get_task(t2["task_id"])["status"]
                if s1 == "Completed" and s2 == "Completed":
                    break
                time.sleep(0.15)
        finally:
            pool.stop()
        self.assertEqual(eng.get_task(t1["task_id"])["status"], "Completed")
        self.assertEqual(eng.get_task(t2["task_id"])["status"], "Completed")

    # 7. New task assigned during heavy video rendering runs immediately on independent queue
    def test_07_new_task_runs_immediately_while_video_rendering_is_busy(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        render_started = threading.Event()
        release_render = threading.Event()
        research_finished_during_render = {"ok": False}

        def slow_render(t, e):
            render_started.set()
            release_render.wait(timeout=5.0)
            return {"assets": {"rendered": True}}

        def fast_research(t, e):
            if render_started.is_set() and not release_render.is_set():
                research_finished_during_render["ok"] = True
            return {"assets": {"topics": ["T1"]}}

        pool = ParallelTaskPool(
            eng,
            {"video_production": slow_render, "research": fast_research},
            poll_interval_sec=0.05,
        )
        eng.create_task("video_production", "Long Documentary", queue_name="rendering")
        pool.start(queue_workers={"rendering": 1, "research": 1})
        try:
            self.assertTrue(render_started.wait(timeout=3.0))
            rt = eng.create_task("research", "Urgent Trend Check", queue_name="research")
            deadline = time.time() + 4.0
            while time.time() < deadline and eng.get_task(rt["task_id"])["status"] != "Completed":
                time.sleep(0.05)
            self.assertEqual(eng.get_task(rt["task_id"])["status"], "Completed")
            self.assertTrue(research_finished_during_render["ok"])
            release_render.set()
        finally:
            pool.stop()

    # 8. GPU rendering fails and CPU fallback succeeds automatically
    def test_08_gpu_render_failure_falls_back_to_cpu_libx264(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        task = eng.create_task("video_production", "GPU Fallback Test", queue_name="rendering", config={"use_ai_failover": False, "segment_count": 2})

        def gpu_fail_runner(seg_idx, seg_path, enc):
            if enc == "h264_nvenc":
                raise RuntimeError("CUDA/NVENC device unavailable")
            return True

        renderer = SegmentRenderRecoveryEngine(prefer_gpu=True, segment_runner=gpu_fail_runner)
        with patch.object(renderer, "_detect_gpu_encoder", return_value="h264_nvenc"):
            res = run_recoverable_video_task(task, eng, videos_root=self.videos_root, render_engine=renderer)
        self.assertTrue(res["render_info"]["gpu_to_cpu_fallback"])
        self.assertTrue(any(h["encoder"] == "h264_nvenc" and not h["ok"] for h in res["render_info"]["encoder_history"]))
        self.assertTrue(any(h["encoder"] == "libx264" and h["ok"] for h in res["render_info"]["encoder_history"]))

    # 9. Background worker crashes unexpectedly -> reassigned to healthy worker
    def test_09_worker_crash_reassigns_task_to_healthy_worker(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        task = eng.create_task("ai_generation", "Worker Crash Reassign", queue_name="ai_generation")
        claimed = eng.claim_next_task("ai_generation", "worker-crashed", lease_sec=-1.0)
        self.assertEqual(claimed["worker_id"], "worker-crashed")
        healed = eng.self_heal_cycle()
        self.assertEqual(healed["stale_leases_recovered"], 1)
        reclaimed = eng.claim_next_task("ai_generation", "worker-healthy-2", lease_sec=60.0)
        self.assertIsNotNone(reclaimed)
        self.assertEqual(reclaimed["worker_id"], "worker-healthy-2")

    # 10. YouTube upload fails midway -> retains completed video, retries ONLY upload (0 re-render!)
    def test_10_youtube_upload_failure_retains_video_and_retries_only_upload(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        task = eng.create_task(
            "video_production", "Upload Retry Only", queue_name="rendering",
            config={"use_ai_failover": False, "segment_count": 2, "publish_youtube": True},
        )
        attempts = {"up": 0}

        def flaky_uploader(mp4_path, seo):
            attempts["up"] += 1
            if attempts["up"] == 1:
                raise ConnectionError("YouTube resumable upload dropped at 60%")
            return "YT_RECOVERED_777"

        r1 = SegmentRenderRecoveryEngine()
        with self.assertRaises(ConnectionError):
            run_recoverable_video_task(task, eng, videos_root=self.videos_root, render_engine=r1, uploader=flaky_uploader)

        # Retry: stage 18 (render) MUST be skipped completely (0 segments rendered!), only upload runs!
        r2 = SegmentRenderRecoveryEngine()
        res = run_recoverable_video_task(task, eng, videos_root=self.videos_root, render_engine=r2, uploader=flaky_uploader)
        self.assertEqual(r2.rendered_segments, [])
        self.assertEqual(res["assets"]["youtube_video_id"], "YT_RECOVERED_777")
        self.assertEqual(attempts["up"], 2)

    # 11 & 12. All AI providers unavailable -> task persists -> providers recover -> task auto-resumes & completes!
    def test_11_and_12_all_providers_down_then_auto_recover_and_complete(self) -> None:
        outage = {"down": True}

        def exec_fn(spec, prompt, sys_inst):
            if outage["down"]:
                raise ProviderFailureError(spec.id, "credits_exhausted", "402 zero credits", status_code=402)
            return f"Recovered answer from {spec.id}"

        failover = ProviderFailoverManager(self.settings, executor=exec_fn)
        eng = PersistentTaskEngine(self.settings, failover_manager=failover)
        task = eng.create_task("ai_generation", "Persist Through Outage", queue_name="ai_generation")

        def ai_handler(t, e):
            out = e.failover.execute_with_failover(t["instructions"], task_id=t["task_id"])
            return {"assets": out}

        pool = ParallelTaskPool(eng, {"ai_generation": ai_handler}, backoff_base_sec=0.05)
        claimed = eng.claim_next_task("ai_generation", "w-ai")
        st_down = pool.execute_one_task(claimed, "w-ai")
        self.assertEqual(st_down, "Waiting for Credits")

        # Scenario 12: Provider recovers -> self-heal automatically resumes waiting task!
        outage["down"] = False
        failover.reset_provider("groq")
        healed = eng.self_heal_cycle()
        self.assertEqual(healed["credits_resumed"], 1)
        self.assertEqual(eng.get_task(task["task_id"])["status"], "Recovering")

        reclaimed = eng.claim_next_task("ai_generation", "w-ai")
        st_ok = pool.execute_one_task(reclaimed, "w-ai")
        self.assertEqual(st_ok, "Completed")

    # 13. Database connection temporarily lost -> transient retry succeeds without corruption
    def test_13_temporary_database_lock_recovers_cleanly(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        real_connect = sqlite3.connect
        tries = {"n": 0}

        def flaky_connect(*args, **kwargs):
            tries["n"] += 1
            if tries["n"] == 1:
                raise sqlite3.OperationalError("database is locked")
            return real_connect(*args, **kwargs)

        with patch("modules.task_engine.sqlite3.connect", side_effect=flaky_connect):
            created = eng.create_task("general", "DB Lock Recovery", queue_name="general")
        self.assertGreaterEqual(tries["n"], 2)
        self.assertIsNotNone(eng.get_task(created["task_id"]))

    # 14. Browser closed during video generation -> headless background worker completes independently
    def test_14_headless_background_worker_completes_without_browser(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        task = eng.create_task("video_production", "Headless Browser-Closed Video", queue_name="rendering", config={"use_ai_failover": False, "segment_count": 2})
        pool = ParallelTaskPool(
            eng,
            {"video_production": lambda t, e: run_recoverable_video_task(t, e, videos_root=self.videos_root)},
            poll_interval_sec=0.05,
        )
        pool.start(queue_workers={"rendering": 1})
        try:
            deadline = time.time() + 20.0
            while time.time() < deadline and eng.get_task(task["task_id"])["status"] != "Completed":
                time.sleep(0.1)
        finally:
            pool.stop()
        done = eng.get_task(task["task_id"])
        self.assertEqual(done["status"], "Completed")
        self.assertTrue(Path(done["output_path"]).is_file())

    # 15. Duplicate task execution attempted -> idempotency key returns existing Task ID
    def test_15_duplicate_task_execution_prevented_by_idempotency(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        first = eng.create_task("research", "Same Request", queue_name="research", idempotency_key="unique-op-42")
        second = eng.create_task("research", "Same Request", queue_name="research", idempotency_key="unique-op-42")
        self.assertFalse(first["deduplicated"])
        self.assertTrue(second["deduplicated"])
        self.assertEqual(first["task_id"], second["task_id"])
        self.assertEqual(len(eng.list_tasks()), 1)

    # 16. Disk space becomes insufficient -> moves to Waiting for Resources + fires critical notification
    def test_16_insufficient_disk_space_pauses_in_waiting_for_resources(self) -> None:
        low_disk_mon = SystemResourceMonitor(self.root, min_free_disk_gb=999_999.0)
        eng = PersistentTaskEngine(self.settings, resource_monitor=low_disk_mon)
        task = eng.create_task("video_production", "Low Disk Video", queue_name="rendering")
        pool = ParallelTaskPool(eng, {"video_production": lambda t, e: {"output_path": ""}})
        claimed = eng.claim_next_task("rendering", "w-render")
        st = pool.execute_one_task(claimed, "w-render")
        self.assertEqual(st, "Waiting for Resources")
        notifs = eng.list_notifications()
        self.assertTrue(any(n["event_type"] == "resource_critical" for n in notifs))

    # 17. Owner cancellation requested during recovery -> strictly respected and halted
    def test_17_owner_cancellation_during_recovery_halts_execution(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        task = eng.create_task("ai_generation", "Cancel Me During Recovery", queue_name="ai_generation")
        eng.update_task(task["task_id"], status="Recovering", retry_count=2)
        eng.control_task(task["task_id"], "cancel")
        self.assertEqual(eng.get_task(task["task_id"])["status"], "Cancelled")
        # Must NEVER be claimed by any worker after owner cancellation
        self.assertIsNone(eng.claim_next_task("ai_generation", "w-1"))


if __name__ == "__main__":
    unittest.main()
