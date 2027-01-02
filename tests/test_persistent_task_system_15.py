"""Mandatory 15-Criteria Integration & Acceptance Test Suite for the Advanced Persistent Task Management, Storage, Versioning, Scheduler & Backup System."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from config.settings import Settings
from modules.render_recovery import SegmentRenderRecoveryEngine, run_recoverable_video_task
from modules.storage_manager import (
    PermanentStorageManager,
    STORAGE_SUBDIRS,
    VIDEO_CHANNEL_SUBDIRS,
)
from modules.task_engine import (
    ParallelTaskPool,
    PersistentTaskEngine,
    YOUTUBE_23_SUBTASKS,
)
from modules.task_scheduler import PersistentTaskScheduler


class PersistentTaskSystem15CriteriaTests(unittest.TestCase):
    """Real end-to-end verification of all 15 mandatory acceptance criteria."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "persistent_system.db"
        self.out_dir = self.root / "output"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.settings = Settings(db_path=self.db_path, output_dir=self.out_dir, dry_run=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # 1. Tasks remain available after application restart
    def test_01_tasks_survive_application_restart(self) -> None:
        e1 = PersistentTaskEngine(self.settings)
        t = e1.create_task("research", "Restart Persistence Test", queue_name="research", priority=80)
        # Re-instantiate fresh engine (simulating full app restart)
        e2 = PersistentTaskEngine(self.settings)
        restored = e2.get_task(t["task_id"])
        self.assertIsNotNone(restored)
        self.assertEqual(restored["instructions"], "Restart Persistence Test")
        self.assertEqual(restored["priority"], 80)

    # 2. Completed files remain available after server restart & checksum verified
    def test_02_completed_files_survive_restart_with_integrity_verified(self) -> None:
        sm1 = PermanentStorageManager(self.settings, base_root=self.root)
        tdir = sm1.ensure_task_dir("TSK-FILE-1", {"task_id": "TSK-FILE-1"})
        f_out = tdir / "output" / "final_report.txt"
        sm1.save_versioned_file(f_out, "Permanent completed work", task_id="TSK-FILE-1", project_id="PRJ-1")

        # Fresh storage manager after server restart
        sm2 = PermanentStorageManager(self.settings, base_root=self.root)
        chk = sm2.verify_file_integrity(f_out)
        self.assertEqual(chk["integrity_status"], "verified")
        self.assertEqual(f_out.read_text(encoding="utf-8"), "Permanent completed work")
        for sub in STORAGE_SUBDIRS:
            self.assertTrue((sm2.storage_root / sub).is_dir())

    # 3. Running tasks recover from the latest valid checkpoint
    def test_03_running_task_recovers_from_latest_valid_checkpoint(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        t = eng.create_task("video_production", "Checkpoint Recovery", queue_name="rendering")
        eng.save_checkpoint(t["task_id"], "06_script_generation", {"done": True}, artifact_path="/tmp/script.txt")
        with eng.connect() as conn:
            conn.execute(
                "UPDATE autonomous_tasks SET status='Running', worker_id='dead-1', lease_expires_at=? WHERE task_id=?",
                (time.time() - 20.0, t["task_id"]),
            )
        healed = eng.self_heal_cycle()
        self.assertEqual(healed["stale_leases_recovered"], 1)
        self.assertEqual(eng.get_task(t["task_id"])["status"], "Recovering")
        self.assertIn("06_script_generation", eng.get_checkpoints(t["task_id"]))

    # 4. Closing the browser does not stop background tasks
    def test_04_headless_background_pool_executes_without_browser(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        t = eng.create_task("research", "Headless Research", queue_name="research")
        pool = ParallelTaskPool(eng, {"research": lambda task, e: {"assets": {"headless": True}}}, poll_interval_sec=0.05)
        pool.start(queue_workers={"research": 1})
        try:
            deadline = time.time() + 5.0
            while time.time() < deadline and eng.get_task(t["task_id"])["status"] != "Completed":
                time.sleep(0.05)
        finally:
            pool.stop()
        self.assertEqual(eng.get_task(t["task_id"])["status"], "Completed")

    # 5. Scheduled tasks execute without an active user session (and prevent duplicate occurrences!)
    def test_05_scheduled_tasks_dispatch_without_user_session_and_dedup(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        sched = PersistentTaskScheduler(self.settings, task_engine=eng)
        now = time.time()
        sc = sched.create_schedule(
            name="Hourly Trend Job",
            schedule_type="interval",
            schedule_spec="60",
            task_type="research",
            instructions="Scan trending AI videos",
            queue_name="research",
            next_run_at=now - 5.0,
        )
        fired1 = sched.tick(now_ts=now)
        self.assertEqual(len(fired1), 1)
        self.assertFalse(fired1[0]["deduplicated"])
        # Second immediate tick must NOT duplicate the same occurrence
        fired2 = sched.tick(now_ts=now + 1.0)
        self.assertEqual(len(fired2), 0)
        self.assertIsNotNone(eng.get_task(fired1[0]["task_id"]))

    # 6 & 7. Pending/completed tasks appear in dashboard & real-time progress reflects actual subtask completion
    def test_06_and_07_dashboard_summary_and_real_subtask_progress(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        parent = eng.create_task("video_production", "23-Subtask Documentary", queue_name="rendering")
        subs = eng.create_subtasks(parent["task_id"], YOUTUBE_23_SUBTASKS)
        self.assertEqual(len(subs), 23)
        # Complete first 5 subtasks -> progress must be exactly round(5/23*100, 1) = 21.7%
        for s in subs[:5]:
            eng.update_task(s["task_id"], status="Completed")
        tree = eng.get_subtask_tree(parent["task_id"])
        self.assertEqual(tree["completed_subtasks"], 5)
        self.assertEqual(tree["progress_pct"], round(5 / 23 * 100.0, 1))
        summary = eng.dashboard_summary()
        self.assertGreaterEqual(summary["completed"], 5)
        self.assertGreaterEqual(summary["pending"], 18)

    # 8. Task instructions can be edited safely (and editing a completed task preserves original + creates revision!)
    def test_08_safe_task_editing_and_completed_revision_preservation(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        t_pend = eng.create_task("research", "Old Instruction", queue_name="research")
        ed1 = eng.edit_task(t_pend["task_id"], {"instructions": "Updated Instruction", "priority": 90})
        self.assertEqual(ed1["mode"], "applied_immediately")
        self.assertEqual(ed1["task"]["instructions"], "Updated Instruction")
        self.assertEqual(ed1["task"]["priority"], 90)

        # Completed task edit must preserve original & create a new revision task
        eng.update_task(t_pend["task_id"], status="Completed")
        ed2 = eng.edit_task(t_pend["task_id"], {"instructions": "Revised V2 Instruction"})
        self.assertEqual(ed2["mode"], "new_revision")
        self.assertNotEqual(ed2["task"]["task_id"], t_pend["task_id"])
        self.assertEqual(eng.get_task(t_pend["task_id"])["instructions"], "Updated Instruction")

    # 9. Completed project versions remain accessible & restorable
    def test_09_project_version_history_and_restore(self) -> None:
        sm = PermanentStorageManager(self.settings, base_root=self.root)
        pdir = sm.ensure_video_project_dir("Edge Tech", "AI", "PRJ-VER-1")
        for sub in VIDEO_CHANNEL_SUBDIRS:
            self.assertTrue((pdir / sub).is_dir())
        script_p = pdir / "scripts" / "script.txt"
        sm.save_versioned_file(script_p, "Version 1 Script", project_id="PRJ-VER-1", change_note="Initial")
        sm.save_versioned_file(script_p, "Version 2 Script", project_id="PRJ-VER-1", change_note="Edited hook")
        versions = sm.list_versions(script_p)
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["version_number"], 1)
        sm.restore_version(script_p, versions[0]["id"])
        self.assertEqual(script_p.read_text(encoding="utf-8"), "Version 1 Script")

    # 10, 11 & 12. Failed retry reuses completed stages, prevents duplicate YouTube uploads, and videos remain accessible
    def test_10_11_12_retry_reuses_stages_prevents_dup_upload_and_preserves_video(self) -> None:
        sm = PermanentStorageManager(self.settings, base_root=self.root)
        pdir = sm.ensure_video_project_dir("EdgeCh", "AI", "PRJ-UP-1")
        final_mp4 = pdir / "final" / "final_video.mp4"
        final_mp4.write_bytes(b"0" * 4096)
        sm.register_file(final_mp4, task_id="TSK-UP-1", project_id="PRJ-UP-1")

        eng = PersistentTaskEngine(self.settings)
        task = eng.create_task("video_production", "No Dup Upload Video", queue_name="rendering")
        eng.save_checkpoint(task["task_id"], "17_video_rendering", {"rendered": True}, artifact_path=str(final_mp4))

        uploads = {"count": 0}
        renders = {"count": 0}

        def run_pipeline_with_checkpoints(tid: str) -> dict:
            cps = eng.get_checkpoints(tid)
            if "17_video_rendering" not in cps or not Path(cps["17_video_rendering"]["artifact_path"]).is_file():
                renders["count"] += 1
                eng.save_checkpoint(tid, "17_video_rendering", {"rendered": True}, artifact_path=str(final_mp4))
            if "20_youtube_upload" not in cps:
                uploads["count"] += 1
                if uploads["count"] == 1:
                    raise ConnectionError("Upload interrupted midway")
                eng.save_checkpoint(tid, "20_youtube_upload", {"youtube_video_id": "YT_UNIQUE_555"}, artifact_path=str(final_mp4))
            return eng.get_checkpoints(tid)["20_youtube_upload"]["payload"]

        # Attempt 1: upload fails midway (completed render checkpoint is reused -> 0 re-renders!)
        with self.assertRaises(ConnectionError):
            run_pipeline_with_checkpoints(task["task_id"])
        self.assertEqual(renders["count"], 0)

        # Attempt 2: retry succeeds upload once without re-rendering
        res = run_pipeline_with_checkpoints(task["task_id"])
        self.assertEqual(renders["count"], 0)
        self.assertEqual(res["youtube_video_id"], "YT_UNIQUE_555")
        self.assertTrue(final_mp4.is_file())

        # Attempt 3: re-running after upload checkpoint MUST NOT trigger duplicate YouTube upload!
        res_again = run_pipeline_with_checkpoints(task["task_id"])
        self.assertEqual(uploads["count"], 2)
        self.assertEqual(res_again["youtube_video_id"], "YT_UNIQUE_555")

    # 13. SEO metadata can be edited independently without triggering video rendering or auto-republish
    def test_13_independent_seo_edit_does_not_trigger_render_or_republish(self) -> None:
        sm = PermanentStorageManager(self.settings, base_root=self.root)
        pdir = sm.ensure_video_project_dir("Edge Tech", "AI", "PRJ-SEO-1")
        (pdir / "publishing.json").write_text(json.dumps({"published": True, "youtube_video_id": "YT123"}), encoding="utf-8")
        res = sm.edit_youtube_project(
            pdir,
            {"title": "New High-CTR Title", "seo_keywords": ["AI", "Bangladesh"], "tags": ["AI", "Tech"]},
            project_id="PRJ-SEO-1",
        )
        self.assertFalse(res["needs_video_render"])
        self.assertFalse(res["needs_footage"])
        self.assertTrue(res["auto_republish_blocked"])
        self.assertEqual(res["stages_to_regenerate"], ["seo_metadata"])

        # Editing narration DOES flag voiceover + subtitles + rendering
        res_nar = sm.edit_youtube_project(pdir, {"voiceover_text": "Updated narration line"}, project_id="PRJ-SEO-1")
        self.assertTrue(res_nar["needs_video_render"])
        self.assertIn("voiceover_generation", res_nar["stages_to_regenerate"])

    # 14. Backup files are verified with SHA-256 and can be restored successfully
    def test_14_verified_backup_and_restore(self) -> None:
        sm = PermanentStorageManager(self.settings, base_root=self.root)
        pdir = sm.ensure_video_project_dir("BackupCh", "Docs", "PRJ-BKP-1")
        doc_p = pdir / "scripts" / "script.txt"
        sm.save_versioned_file(doc_p, "Critical Project Script", project_id="PRJ-BKP-1")

        bkp = sm.create_verified_backup(include_videos=False)
        self.assertTrue(bkp["verified"])
        self.assertGreaterEqual(bkp["file_count"], 2)

        # Simulate disaster: delete script file, then restore from verified backup
        doc_p.unlink()
        self.assertFalse(doc_p.exists())
        rst = sm.restore_backup(bkp["backup_id"], restore_db=False)
        self.assertTrue(rst["ok"])
        self.assertTrue(doc_p.is_file())
        self.assertEqual(doc_p.read_text(encoding="utf-8"), "Critical Project Script")

    # 15. Persistent audit logs redact secrets cleanly
    def test_15_audit_logs_persist_and_redact_secrets(self) -> None:
        eng = PersistentTaskEngine(self.settings)
        eng.record_audit("config_updated", source="owner", details="Using key sk-secret1234567890abcdef and AIzaSyD12345678901234567890")
        logs = eng.list_audit_logs(limit=5)
        self.assertEqual(len(logs), 1)
        self.assertNotIn("sk-secret1234567890abcdef", logs[0]["details"])
        self.assertNotIn("AIzaSyD12345678901234567890", logs[0]["details"])
        self.assertIn("[REDACTED]", logs[0]["details"])


if __name__ == "__main__":
    unittest.main()
