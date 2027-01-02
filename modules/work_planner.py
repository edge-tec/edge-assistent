"""Durable, owner-requested AI writing projects. Dates follow the configured host TZ."""
from datetime import datetime
import hashlib
import json
import time

from modules.task_engine import ReviewRequired

STEPS = (
    ("পরিকল্পনা", "Break the goal into concrete subtasks, constraints and acceptance criteria."),
    ("খসড়া", "Use the plan to produce the requested deliverable. Flag any work requiring external action."),
    ("যাচাই", "Review the draft against the goal and plan. Return the corrected final deliverable and state any unresolved gaps."),
)


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS work_steps(
        task_id TEXT PRIMARY KEY, plan TEXT, project TEXT, goal TEXT, deadline REAL,
        step INTEGER, UNIQUE(plan,step))""")
    db.execute("CREATE TABLE IF NOT EXISTS planner_events(event_key TEXT PRIMARY KEY)")


def priority(due, now, step):
    hours = (due-now)/3600
    return (95 if hours <= 0 else 90 if hours <= 6 else 80 if hours <= 24
            else 65 if hours <= 72 else 45) + step


def submit(engine, project, goal, due):
    project, goal = project.strip(), goal.strip()
    if not project or not goal or not time.time() < due < 4102444800:
        raise ValueError("প্রকল্প, লক্ষ্য ও ভবিষ্যতের সময় দিন।")
    plan = hashlib.sha256(json.dumps([project,goal,due]).encode()).hexdigest()
    with engine.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        init(db)
        if db.execute("SELECT emergency_stop FROM emergency_control WHERE id=1").fetchone()[0]:
            raise ValueError("Emergency Stop চালু আছে।")
        previous = []
        for step, (_, instruction) in enumerate(STEPS):
            task = engine._insert_task(db,"ai_generation",
                f"{instruction} Respond in the language of the goal. Never claim external actions.\nGoal: {goal}",
                "ai_generation",{},priority(due,time.time(),step),previous,f"plan:{plan}:{step}")
            tid = task["task_id"]
            db.execute("INSERT OR IGNORE INTO work_steps VALUES(?,?,?,?,?,?)",
                       (tid,plan,project,goal,due,step))
            previous = [tid]
    return plan


def references(engine, tid):
    with engine.connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='work_steps'").fetchone():
            return None
        row = db.execute("SELECT plan,step FROM work_steps WHERE task_id=?", (tid,)).fetchone()
        if not row:
            return None
        rows = db.execute("""SELECT t.status,t.assets_json FROM work_steps w
            JOIN autonomous_tasks t USING(task_id) WHERE w.plan=? AND w.step<? ORDER BY w.step""",
            tuple(row)).fetchall()
    texts = []
    for item in rows:
        text = json.loads(item["assets_json"]).get("text","")
        if item["status"] != "Completed" or not text.strip():
            raise ReviewRequired("Missing project prerequisite")
        texts.append(text[:10000])
    if len(texts) != row["step"]:
        raise ReviewRequired("Incomplete project")
    return texts


def verify(text, prior):
    if prior is not None and (len(text.strip()) < 30 or text.strip() in [p.strip() for p in prior]):
        raise ReviewRequired("Project output too short or unchanged. Review before retrying.")


def listing(db):
    return [dict(r) for r in db.execute("""SELECT w.*,t.status,t.priority FROM work_steps w
        JOIN autonomous_tasks t USING(task_id) WHERE t.archived=0
        ORDER BY w.deadline,w.project,w.plan,w.step""")]


def tick(engine, now=None):
    now = time.time() if now is None else now
    day = datetime.fromtimestamp(now)
    with engine.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        init(db)
        if db.execute("SELECT emergency_stop FROM emergency_control WHERE id=1").fetchone()[0]:
            return
        def notice(key, kind, tid, title, body):
            if db.execute("INSERT OR IGNORE INTO planner_events VALUES(?)",(key,)).rowcount:
                db.execute("INSERT INTO task_notifications(event_type,task_id,title,message) VALUES(?,?,?,?)",
                           (kind,tid,title,body[:500]))
        rows = listing(db)
        pending = {}
        for r in rows:
            if r["status"] in ("Completed","Cancelled"):
                continue
            pending.setdefault(r["plan"],r)
            if r["status"] in ("Queued","Recovering","Retrying"):
                score = priority(r["deadline"],now,r["step"])
                if score != r["priority"]:
                    db.execute("UPDATE autonomous_tasks SET priority=? WHERE task_id=?", (score,r["task_id"]))
        for key,r in pending.items():
            left = r["deadline"]-now
            if left <= 86400:
                label = "সময় পেরিয়েছে" if left <= 0 else "২৪ ঘণ্টার মধ্যে শেষ করতে হবে"
                notice(key+label,"deadline",r["task_id"],label,
                       f"{r['project']} · {r['goal']} · {r['status']}")
        if day.hour >= 8 and rows:
            lines = [f"{r['project']} · {STEPS[r['step']][0]} · {r['status']} · {r['goal'][:40]}"
                     for r in pending.values()]
            notice(day.date().isoformat(),"daily_briefing","",f"আজকের কাজ · {len(lines)} লক্ষ্য বাকি",
                   "\n".join(lines) or "সব লক্ষ্য বন্ধ বা সম্পন্ন হয়েছে।")
