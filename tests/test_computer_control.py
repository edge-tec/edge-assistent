import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from desktop import companion as pc
from modules.computer_queue import enqueue,exchange
from modules.task_engine import PersistentTaskEngine
from config.settings import Settings


class DesktopTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.engine = PersistentTaskEngine(Settings(db_path=self.root/"jobs.db",dry_run=True))

    def test_one_shot(self):
        e = self.engine
        with self.assertRaises(ValueError):
            enqueue(e,"pc","shell")
        enqueue(e,"pc","Backup")
        self.assertFalse(exchange(e,"other"))
        job = exchange(e,"pc")["id"]
        self.assertFalse(exchange(e,"pc"))
        self.assertTrue(exchange(e,"pc",job)["ok"])
        self.assertFalse(exchange(e,"pc",job)["ok"])
        exchange(e,"pc",job,"done","verified")
        enqueue(e,"pc","Resources")
        job = exchange(e,"pc")["id"]
        e.set_emergency_stop(True)
        e.set_emergency_stop(False)
        self.assertFalse(exchange(e,"pc",job)["ok"])

    def test_local(self):
        with patch.multiple(pc,HOME=self.root,BOX=self.root/"Inbox",OUT=self.root/"Results"):
            pc.prepare()
            (pc.BOX/"a.txt").write_text("hello")
            pc.execute("Organize copies")
            pc.backup()
            with zipfile.ZipFile(next(pc.OUT.glob("*.zip"))) as z:
                self.assertEqual(z.namelist(),["a.txt"])
            with patch("builtins.input",return_value="../jobs.db"),self.assertRaises(ValueError):
                pc.execute("Extract document")
            with patch("builtins.input",side_effect=["test@example.org","Hi","hello"]):
                pc.execute("Draft email")
            self.assertIn("X-Unsent",next(pc.OUT.glob("*.eml")).read_text())
