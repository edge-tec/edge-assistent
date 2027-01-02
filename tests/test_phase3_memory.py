import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from config.settings import Settings
from modules.assistant_state import AssistantState
from modules.memory_store import AssistantMemoryStore
from modules.document_import import extract
from modules.knowledge_rag import BusinessKnowledgeRAG
from modules.automation_learning import writing_context
from modules import video_skills as skills


class PersonalLearningTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)/"test.db"
        self.cfg = Settings(db_path=self.path, gemini_api_key="")

    def test_history(self):
        state = AssistantState(self.path)
        rev = state.configure(True)["revision"]
        with state.connect() as db:
            db.executemany("INSERT INTO voice_context(user,assistant) VALUES(?,?)",
                           [(f"topic{i}",str(i)) for i in range(2100)])
        state.revise_turn(1, "সংশোধন")
        state.save_turn("late", "stale", rev)
        self.assertFalse(state.search_lifetime_history("late"))
        self.assertEqual(state.search_lifetime_history("topic0")[0]["assistant"], "সংশোধন")
        self.assertIn("সংশোধন",[r["assistant"] for r in state.recall("topic0", [{"assistant":"now"}]*5)[-8:]])
        state.revise_turn(1, None)
        self.assertFalse(state.search_lifetime_history("topic0"))

    def test_files(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as doc:
            doc.writestr("word/document.xml", "<doc><p><t>মিরপুর প্যাকেজ</t></p></doc>")
        text = extract("price.docx",stream.getvalue())
        self.assertEqual(text, "মিরপুর প্যাকেজ")
        rag = BusinessKnowledgeRAG(self.cfg)
        with patch.object(rag, "_embed_single", side_effect=AssertionError):
            rag.add_document("price",text,embed=False)
            self.assertIn(text,rag.render_relevant_context("মিরপুর"))
        with self.assertRaises(ValueError):
            extract("bad.docx", b"broken")
        with patch("modules.document_import.subprocess.run") as read:
            read.return_value.stdout = b"price"
            self.assertEqual(extract("price.pdf", b"pdf"), "price")

    def test_combination_and_lessons(self):
        store = AssistantMemoryStore(self.path)
        store.remember("success_short","a","repeatExample")
        store.remember("failure_short","b","avoidExample")
        self.assertNotIn("Example",store.render_for_prompt())
        for key in ("first","second"):
            skills.save(self.path,skills.Skill(key,key,"reference "+key,"standard"))
        skills.set_default(self.path,skills.combine(["first","second"]))
        context, meta = writing_context(self.cfg,"nature","short")
        self.assertEqual(set(meta["skills"]),{"first","second"})
        for word in ("repeatExample","avoidExample","reference first","reference second"):
            self.assertIn(word,context)
        self.assertNotIn("avoidExample",writing_context(self.cfg,"nature","long")[0])
