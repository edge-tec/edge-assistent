"""One worker per project DB. OS releases the lock on process exit."""
import logging
import os
import threading
import time
from config.settings import Settings, setup_logging, live_settings
from modules.operations import Ops
from modules.assistant_state import AssistantState
from modules.proactive_engine import ProactiveEngine


def monitor(ops):
    while True:
        try:
            ops.state("heartbeat",time.time())
        except Exception:
            logging.exception("Worker heartbeat failed")
        time.sleep(5)


def health_watch(ops):
    while True:
        time.sleep(60)
        try:
            ops.monitor_services()
        except Exception:
            logging.exception("Health monitor failed")


def deliveries(ops):
    while True:
        try:
            if not ops.process_one(ops.execute,delivery=True):
                time.sleep(2)
        except Exception:
            logging.exception("Calendar worker failed")
            time.sleep(5)


def watch_videos(ops):
    from modules.youtube_research import VideoResearch
    from modules.keyword_seo import KeywordSEO
    from modules.competitor_analysis import Growth
    while True:
        try:
            current = live_settings()
            if current.db_path.resolve() == ops.path.resolve() and current.youtube_api_key:
                VideoResearch(current).poll()
                Growth(current).poll()
                KeywordSEO(current).poll()
        except Exception as exc:
            logging.warning("YouTube tracking unavailable (%s)",type(exc).__name__)
        time.sleep(300)


def watch_facebook_community(ops):
    from modules.fb_auto_poller import FacebookAutoPoller
    while True:
        try:
            current = live_settings()
            if (
                current.db_path.resolve() == ops.path.resolve()
                and current.fb_page_id
                and current.fb_page_access_token
            ):
                stats = FacebookAutoPoller(current).poll_once()
                if stats.get("comments_replied") or stats.get("dms_replied"):
                    logging.info("FB 24/7 Auto-Poller cycle: %s", stats)
        except Exception as exc:
            logging.warning("Facebook auto-poller cycle error (%s)", type(exc).__name__)
        time.sleep(15)


def watch_competitor_trends(ops):
    """Automated 24/7 competitor viral outlier tracker + YouTube Studio 24h/48h/7d/30d analytics (every 6 hours)."""
    from modules.trend_spy import TrendSpyEngine
    from modules.youtube_studio_engine import AutonomousYouTubeStudio
    time.sleep(45)
    while True:
        try:
            current = live_settings()
            if current.db_path.resolve() == ops.path.resolve():
                spy = TrendSpyEngine(current)
                if spy.list_competitors():
                    res = spy.scan_all_competitors(max_outliers_per_channel=3)
                    logging.info("Automated Competitor Trend Spy scan: %s channels", res.get("scanned_channels", 0))
                astats = AutonomousYouTubeStudio(current).poll_published_analytics()
                if astats.get("recorded"):
                    logging.info("Autonomous YT Studio analytics snapshots recorded: %s", astats)
        except Exception as exc:
            logging.warning("Competitor Trend Spy / Studio analytics cycle error (%s)", type(exc).__name__)
        time.sleep(6 * 3600)


def watch_studio(ops):
    from modules.studio_plans import Plans
    while True:
        try:
            cfg = live_settings()
            if cfg.db_path.resolve() == ops.path.resolve():
                plans = Plans(cfg)
                plans.tick()
                plans.dispatch()
                ops.state("studio_heartbeat",time.time())
                ops.state("channel_worker",time.time())
        except Exception as exc:
            logging.warning("Studio schedule cycle failed (%s)",type(exc).__name__)
        time.sleep(15)


def start_autonomous_task_pool(ops):
    """Run the multi-queue parallel worker pool & self-healing engine 24/7 independent of any browser session."""
    from modules.fb_auto_poller import FacebookAutoPoller
    from modules.render_recovery import run_recoverable_video_task
    from modules.task_engine import ParallelTaskPool, PersistentTaskEngine
    from modules.youtube_studio_engine import AutonomousYouTubeStudio

    cfg = live_settings()
    engine = PersistentTaskEngine(cfg)

    def _handle_research(task, eng):
        eng.update_task(task["task_id"], status="Processing", current_stage="live_topic_research", progress_pct=40.0)
        studio = AutonomousYouTubeStudio(live_settings())
        topics = studio.discover_live_topics(task["instructions"], allow_network=True)
        eng.save_checkpoint(task["task_id"], "research_complete", {"topics": topics})
        return {"assets": {"topics": topics}}

    def _handle_ai(task, eng):
        eng.update_task(task["task_id"], status="Processing", current_stage="ai_generation", progress_pct=35.0)
        res = eng.failover.execute_with_failover(
            prompt=task["instructions"],
            system_instruction="You are Edge Assistant. Complete the assigned task thoroughly.",
            task_id=task["task_id"],
            on_switch=lambda f, t, r: eng.update_task(task["task_id"], status="Switching API", active_provider=t, backup_provider=f),
        )
        eng.save_checkpoint(task["task_id"], "ai_output", res)
        return {"assets": {"provider": res["provider_id"], "text": res["text"][:1000]}}

    def _handle_fb(task, eng):
        eng.update_task(task["task_id"], status="Processing", current_stage="facebook_sync", progress_pct=50.0)
        stats = FacebookAutoPoller(live_settings()).poll_once()
        eng.save_checkpoint(task["task_id"], "facebook_sync", stats)
        return {"assets": stats}

    handlers = {
        "video_production": run_recoverable_video_task,
        "research": _handle_research,
        "ai_generation": _handle_ai,
        "facebook_automation": _handle_fb,
        "default": _handle_ai,
    }
    pool = ParallelTaskPool(engine, handlers)
    pool.start(queue_workers={"research": 2, "ai_generation": 2, "rendering": 1, "publishing": 1, "general": 2})
    return pool


def main():
    cfg = Settings()
    setup_logging(cfg)
    ops = Ops(cfg)
    with open(str(ops.path)+".worker.lock","a+b") as lock:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        ops.recover()
        threading.Thread(target=watch_studio,args=(ops,),daemon=True).start()
        threading.Thread(target=monitor,args=(ops,),daemon=True).start()
        threading.Thread(target=health_watch,args=(ops,),daemon=True).start()
        threading.Thread(target=deliveries,args=(ops,),daemon=True).start()
        threading.Thread(target=watch_videos,args=(ops,),daemon=True).start()
        threading.Thread(target=watch_facebook_community,args=(ops,),daemon=True).start()
        threading.Thread(target=watch_competitor_trends,args=(ops,),daemon=True).start()
        start_autonomous_task_pool(ops)
        next_check = 0
        while True:
            if time.monotonic() >= next_check:
                try:
                    AssistantState(ops.path).purge_expired()
                    ops.daily_backup()
                except Exception as exc:
                    ops.state("backup_error", type(exc).__name__)
                    logging.exception("Backup failed")
                try:
                    current = live_settings()
                    if current.db_path.resolve() != ops.path.resolve():
                        raise RuntimeError("Database path changed. Restart worker.")
                    ProactiveEngine(current).run_cycle()
                except Exception:
                    logging.exception("Proactive alert cycle failed")
                next_check = time.monotonic()+300
            if not ops.process_one(ops.execute,delivery=False):
                time.sleep(2)


if __name__ == "__main__":
    main()
