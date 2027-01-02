"""Local activity summaries and explicitly selected writing references."""
from datetime import datetime
from modules import skill_learning, video_skills


def writing_context(cfg, topic, profile):
    if profile not in ("short", "long", "reels"):
        return "", {}
    packs = video_skills.resolve(cfg, topic)
    if not packs:
        suggested = video_skills.recommend(video_skills.catalog(cfg.db_path), topic)
        packs = [suggested] if suggested else []
    pack = packs[0] if packs else None
    from modules.memory_store import AssistantMemoryStore
    store = AssistantMemoryStore(cfg.db_path)
    with store.connect() as db:
        lessons = db.execute("""SELECT category, fact_value FROM assistant_memory
            WHERE category IN (?,?) ORDER BY updated_at DESC,id DESC LIMIT 6""",
            ("success_"+profile, "failure_"+profile)).fetchall()
    hints = "\n".join(("Repeat: " if tag.startswith("success") else "Avoid: ") + note[:300]
                       for tag, note in lessons)
    edits = skill_learning.examples(cfg.db_path, profile)
    performance = skill_learning.guidance(cfg, profile)
    context = "\n".join(filter(None, [
        *(item.context()[:4000//len(packs)] for item in packs), edits, performance, hints
    ]))
    return context, {"format": profile, "skill": pack.key if pack else None,
                     "skills": {item.key:item.revision for item in packs}, "lessons":len(lessons),
                     "revision": pack.revision if pack else None,
                     "approved_examples": bool(edits), "performance": bool(performance)}


def snapshot(engine):
    """Keep private memory, prompts and provider output out of daily summaries."""
    with engine.connect() as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        counts = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] if t in tables else 0
                  for t in ("assistant_memory", "assistant_reminders", "knowledge_docs",
                            "skill_edits", "video_skill_versions", "publishing_accounts",
                            "yt_studio_projects", "channel_publish_schedules")}
        states = dict(db.execute("""SELECT status, count(*) FROM autonomous_tasks
            WHERE archived=0 AND task_type!='learning_digest' GROUP BY status"""))
        active = db.execute("SELECT count(*) FROM task_schedules WHERE enabled=1").fetchone()[0] if "task_schedules" in tables else 0
        runs = dict(db.execute("""SELECT t.status, count(*) FROM schedule_runs r
            JOIN autonomous_tasks t ON t.task_id=r.task_id
            WHERE r.triggered_at >= datetime('now','localtime','-1 day')
            AND t.task_type!='learning_digest' GROUP BY t.status""")) if "schedule_runs" in tables else {}
    results = {}
    for fmt in ("long", "short", "reels"):
        candidates = [g for g in skill_learning.performance(engine.settings,fmt) if g["uploads"] >= 3]
        if candidates:
            top = candidates[0]
            results[fmt] = {key:top[key] for key in ("label","uploads","retention")}
    return {"generated_at": datetime.now().isoformat(timespec="seconds"), "counts":counts,
            "active_schedules":active, "task_states":states, "scheduled_24h":runs,
            "performance": results}


def run_digest(task, engine):
    tid = task["task_id"]
    engine.check_not_cancelled(tid)
    saved = engine.get_checkpoints(tid).get("daily_summary")
    if saved:
        return {"assets": saved["payload"]}
    data = snapshot(engine)
    engine.save_checkpoint(tid, "daily_summary", data)
    return {"assets":data}
