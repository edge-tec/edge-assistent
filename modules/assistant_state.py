"""Single-admin conversational context and short-lived, single-use approvals."""
import json
import re
import secrets
import time
from typing import Any

from modules.memory_store import AssistantMemoryStore
from modules import access


class AssistantState(AssistantMemoryStore):
    ADDRESSES = ("বস", "স্যার", "সম্বোধন ছাড়া")
    LENGTHS = ("স্বাভাবিক", "সংক্ষিপ্ত", "বিস্তারিত")


    def initialize(self):
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS speech_pronunciation(term TEXT PRIMARY KEY, spoken TEXT);
            CREATE TABLE IF NOT EXISTS vocabulary(term TEXT PRIMARY KEY, meaning TEXT);
            CREATE TABLE IF NOT EXISTS voice_context(
                id INTEGER PRIMARY KEY,user TEXT,assistant TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS voice_preferences(
                id INTEGER PRIMARY KEY,remember INTEGER DEFAULT 0,revision INTEGER DEFAULT 0);
            INSERT OR IGNORE INTO voice_preferences(id) VALUES(1);
            CREATE TABLE IF NOT EXISTS assistant_style(
                id INTEGER PRIMARY KEY CHECK(id=1), address TEXT, length TEXT);
            CREATE TABLE IF NOT EXISTS voice_approvals(
                id TEXT PRIMARY KEY,kind TEXT,payload TEXT,expires REAL);
            """)

    def pronunciations(self):
        with self.connect() as db:
            return dict(db.execute("SELECT term,spoken FROM speech_pronunciation ORDER BY term"))

    def save_pronunciations(self, text):
        entries = {}
        for line in text.splitlines():
            if not line.strip():
                continue
            term,_,spoken = line.partition("=")
            term, spoken = term.strip(), spoken.strip()
            if not (1 <= len(term) <= 60 and 1 <= len(spoken) <= 100) or len(entries)>=40:
                raise ValueError("শব্দ = উচ্চারণ লিখুন। সর্বোচ্চ ৪০টি শব্দ।")
            if any(t.casefold()==term.casefold() for t in entries) or any(c in spoken for c in "<>="):
                raise ValueError("একই শব্দ দুবার বা বিশেষ ট্যাগ ব্যবহার করবেন না।")
            entries[term] = spoken
        with self.connect() as db:
            db.execute("DELETE FROM speech_pronunciation")
            db.executemany("INSERT INTO speech_pronunciation VALUES(?,?)", entries.items())

    def spoken(self, text):
        from modules.voice_personal import pronounce
        return pronounce(text,self.pronunciations())

    def vocabulary(self):
        with self.connect() as db:
            return dict(db.execute("SELECT term,meaning FROM vocabulary ORDER BY term"))

    def save_words(self, text):
        words = {}
        for line in text.splitlines():
            if not line.strip():
                continue
            term, _, meaning = (part.strip() for part in line.partition("="))
            if not term or not meaning or len(term)>60 or len(meaning)>100 or len(words)>=40:
                raise ValueError("প্রতি লাইনে শব্দ = অর্থ লিখুন। সর্বোচ্চ ৪০টি শব্দ।")
            words[term] = meaning
        with self.connect() as db:
            db.execute("DELETE FROM vocabulary")
            db.executemany("INSERT INTO vocabulary VALUES(?,?)",words.items())

    def style(self):
        with self.connect() as db:
            row = db.execute("SELECT address,length FROM assistant_style WHERE id=1").fetchone()
            return tuple(row) if row else (self.ADDRESSES[0], self.LENGTHS[0])

    def save_style(self, address, length):
        if address not in self.ADDRESSES or length not in self.LENGTHS:
            raise ValueError("Invalid assistant style")
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO assistant_style VALUES(1,?,?)",(address,length))

    def purge_expired(self):
        # Keep lifetime conversation history in voice_context permanently; only purge expired 5-min approval tokens.
        with self.connect() as db:
            db.execute("DELETE FROM voice_approvals WHERE expires<=?",(time.time(),))

    def preferences(self):
        import os
        with self.connect() as db:
            row = db.execute("SELECT remember,revision FROM voice_preferences WHERE id=1").fetchone()
            remember_flag = bool(row[0])
            if not remember_flag and os.getenv("LIFETIME_MEMORY_ENABLED", "").strip().lower() in ("1", "true", "yes", "on"):
                remember_flag = True
            return {"remember":remember_flag,"revision":row[1]}

    def configure(self, remember, clear=False):
        with self.connect() as db:
            db.execute("UPDATE voice_preferences SET remember=?,revision=revision+1 WHERE id=1",(remember,))
            if clear:
                db.execute("DELETE FROM voice_context")
        return self.preferences()

    def save_turn(self, user, answer, revision):
        import os
        force_lifetime = os.getenv("LIFETIME_MEMORY_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")
        with self.connect() as db:
            if force_lifetime:
                db.execute("""INSERT INTO voice_context(user,assistant,created)
                    SELECT ?,?,? FROM voice_preferences WHERE revision=?""",
                    (user[:1200],answer[:2400],time.time(),revision))
            else:
                db.execute("""INSERT INTO voice_context(user,assistant,created)
                    SELECT ?,?,? FROM voice_preferences WHERE remember=1 AND revision=?""",
                    (user[:1200],answer[:2400],time.time(),revision))

    def revise_turn(self, turn_id, answer):
        with self.connect() as db:
            if answer is None:
                db.execute("DELETE FROM voice_context WHERE id=?", (turn_id,))
            elif answer.strip():
                db.execute("UPDATE voice_context SET assistant=? WHERE id=?", (answer[:2400], turn_id))
            else:
                raise ValueError("Empty correction")
            db.execute("UPDATE voice_preferences SET revision=revision+1 WHERE id=1")

    def recall(self, query, recent):
        if not self.preferences()["remember"]:
            return recent
        with self.connect() as db:
            latest_rows = db.execute("SELECT * FROM voice_context ORDER BY id DESC LIMIT 6").fetchall()

        def words(text):
            return set(re.findall(r"[a-z0-9\u0980-\u09ff]{3,}",text.lower()))
        terms = words(query)
        def score(row):
            return len(terms & words(row["user"]+" "+row["assistant"]))

        known = {t.get("assistant","")[:2400] for t in recent}
        chosen: dict[int, Any] = {}

        # 1. Always restore recent chronological turns on reconnect so immediate continuity is never lost
        for row in latest_rows:
            if row["assistant"] not in known:
                chosen[row["id"]] = row
                known.add(row["assistant"])

        # 2. Also pull up to 4 keyword-matched older turns from lifetime history
        if terms:
            matched = 0
            import heapq
            with self.connect() as db:
                rows = db.execute("SELECT * FROM voice_context ORDER BY id DESC")
                ranked = heapq.nlargest(20, rows, key=score)
            for row in ranked:
                if row["id"] in chosen or row["assistant"] in known:
                    continue
                if score(row) > 0:
                    chosen[row["id"]] = row
                    known.add(row["assistant"])
                    matched += 1
                    if matched >= 4:
                        break

        restored = [{"user": r["user"], "assistant": r["assistant"]} for r in sorted(chosen.values(), key=lambda r: r["id"])]
        # Preserve the strongest historical match within the agent's eight-turn budget.
        if terms and chosen:
            best = max(chosen.values(), key=score)
            if score(best) and best["assistant"] not in {r["assistant"] for r in restored[-(8-min(5,len(recent))):]}:
                budget = 7-min(5,len(recent))
                restored = [{"user":best["user"],"assistant":best["assistant"]}] + restored[-budget:]
        return restored + recent[-5:]

    def search_lifetime_history(self, query: str = "", limit: int = 20) -> list[dict]:
        """Search and return lifetime saved conversation turns with timestamps."""
        from datetime import datetime
        import heapq
        terms = set((query or "").lower().split())
        def score(row):
            blob = (row["user"]+" "+row["assistant"]).lower()
            return sum(t in blob for t in terms)
        with self.connect() as db:
            rows = db.execute("SELECT * FROM voice_context ORDER BY id DESC")
            picked = ([r for r in heapq.nlargest(limit, rows, key=score) if score(r)]
                      if terms else rows.fetchmany(limit))
        out = []
        for r in picked:
            ts = datetime.fromtimestamp(float(r["created"])).strftime("%Y-%m-%d %H:%M") if r["created"] else ""
            out.append({"id": r["id"], "time": ts, "user": r["user"], "assistant": r["assistant"]})
        return out

    def lifetime_stats(self) -> dict[str, int]:
        import sqlite3
        with self.connect() as db:
            total_turns = db.execute("SELECT COUNT(*) FROM voice_context").fetchone()[0]
            try:
                total_facts = db.execute("SELECT COUNT(*) FROM assistant_memory").fetchone()[0]
            except sqlite3.Error:
                total_facts = 0
        return {"total_conversation_turns": int(total_turns), "total_saved_facts": int(total_facts)}

    def request_action(self, cfg, kind, payload):
        proposal = self.propose(kind, payload)
        if access.task_session():
            return self.decide(proposal["id"], True, cfg)
        return proposal

    def propose(self, kind, payload):
        data = json.dumps(payload,ensure_ascii=False,sort_keys=True,allow_nan=False)
        with self.connect() as db:
            db.execute("DELETE FROM voice_approvals WHERE expires<=?",(time.time(),))
            row = db.execute("SELECT id FROM voice_approvals WHERE kind=? AND payload=?",(kind,data)).fetchone()
            key = row[0] if row else secrets.token_urlsafe(20)
            if not row:
                db.execute("INSERT INTO voice_approvals VALUES(?,?,?,?)",(key,kind,data,time.time()+300))
        return {"status":"awaiting_approval","id":key,"message":"Pending. Ask the admin to review the confirmation card."}

    def draft(self, cfg, kind, item_id):
        from modules.executive_actions import ExecutiveActionEngine
        item = ExecutiveActionEngine(cfg).get_deliverable(item_id)
        if not item:
            raise ValueError("Draft unavailable")
        return self.request_action(cfg,kind,{"id":item_id,"title":item["title"],"content":item["content"],
            "destination":cfg.fb_page_id if kind=="facebook" else cfg.telegram_chat_id,"dry_run":cfg.dry_run})

    def pending(self):
        with self.connect() as db:
            db.execute("DELETE FROM voice_approvals WHERE expires<=?",(time.time(),))
            return [dict(r,payload=json.loads(r["payload"])) for r in db.execute("SELECT * FROM voice_approvals ORDER BY expires")]

    @staticmethod
    def needs_pin(kind,cfg):
        if access.task_session():
            return False
        from modules.owner_voice import enabled
        if kind=="memory":
            return enabled(cfg)
        return kind in {"video","facebook","telegram","email","whatsapp"} and (not cfg.dry_run or enabled(cfg))

    def decide(self, key, approve, cfg, pin=""):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT kind,payload FROM voice_approvals WHERE id=? AND expires>?",(key,time.time())).fetchone()
            if not row:
                raise ValueError("Expired or already handled")
            if approve and self.needs_pin(row[0],cfg):
                from modules.owner_voice import require_action
                require_action(cfg,pin)
            db.execute("DELETE FROM voice_approvals WHERE id=?",(key,))
        if not approve:
            return {"status":"cancelled"}
        kind, data = row[0],json.loads(row[1])
        if data.get("dry_run",cfg.dry_run) != cfg.dry_run:
            raise ValueError("Mode changed. Request approval again.")
        if kind == "memory":
            AssistantMemoryStore(cfg.db_path).remember(**data)
            return {"status":"saved"}
        if kind == "research_render":
            from modules.intelligence import Intelligence
            from modules.operations import Ops
            selected = next((r for r in Intelligence(cfg).saved() if r["id"]==data["id"]),None)
            if not selected or any(selected[k]!=data[k] for k in ("topic","region","language")):
                raise ValueError("Saved research changed. Request approval again.")
            job = Ops(cfg).enqueue_research(selected,data["profile"])
            return {"status":"queued","job_id":job,"local_only":True}
        if kind == "video":
            from modules.operations import Ops
            if [cfg.fb_page_id,cfg.telegram_chat_id,cfg.youtube_channel_id] != data["destinations"]:
                raise ValueError("Destination changed")
            return {"status":"queued","job_id":Ops(cfg).enqueue("video",data["topic"],data["format"])}
        if kind == "ledger":
            from modules.weekly_report import WeeklyReportEngine
            WeeklyReportEngine(cfg).add_entry(**data)
            return {"status":"saved"}
        if kind in ("facebook","telegram"):
            from modules.executive_actions import ExecutiveActionEngine
            engine = ExecutiveActionEngine(cfg)
            item = engine.get_deliverable(data["id"])
            destination = cfg.fb_page_id if kind=="facebook" else cfg.telegram_chat_id
            if not item or item["content"] != data["content"] or item["title"] != data["title"] or destination != data["destination"]:
                raise ValueError("Draft or destination changed")
            result = (engine.publish_to_facebook if kind=="facebook" else engine.send_to_telegram)(data["id"])
            return {"status":result["status"]}
        if kind == "whatsapp":
            from modules.multi_publisher import MultiPlatformEngine
            res = MultiPlatformEngine(cfg).send_whatsapp_message(data["to_phone"], data["text"])
            return {"status":res.get("status","sent"), "detail":res.get("message","")}
        if kind == "email":
            from modules.executive_automation import ExecutiveAutomationEngine
            res = ExecutiveAutomationEngine(cfg).send_email_smtp(data["to"], data["subject"], data["body"])
            return {"status":res.get("status","sent"), "detail":res.get("message","")}
        raise ValueError("Unknown action")
