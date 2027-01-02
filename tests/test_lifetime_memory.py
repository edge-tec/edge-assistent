"""Unit tests for permanent lifetime conversation memory across reconnects and all AI providers."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config.settings import Settings
from database.db import VideoBrainDB
from modules.assistant_state import AssistantState
from modules.voice_tools import VoiceToolRegistry


class LifetimeMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "life.db"
        self.settings = Settings(db_path=self.db_path)
        self.db = VideoBrainDB(self.db_path)
        self.state = AssistantState(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_lifetime_turns_never_deleted_and_survive_reconnect(self) -> None:
        rev = self.state.configure(True)["revision"]
        self.state.save_turn("মিরপুর ১০ এ আমার অফিস", "জ্বী বস, মনে রাখলাম আপনার অফিস মিরপুর ১০-এ।", rev)
        for i in range(110):
            self.state.save_turn(f"টাস্ক {i}", f"সম্পন্ন {i}", rev)
        # Purge must NOT erase lifetime conversation history
        self.state.purge_expired()

        # Fresh connection (new AssistantState instance, empty recent=[])
        reconnected = AssistantState(self.db_path)
        stats = reconnected.lifetime_stats()
        self.assertEqual(stats["total_conversation_turns"], 111)

        # Recalling with empty recent restores recent continuity + older keyword-matched memory!
        recalled = reconnected.recall("মিরপুর অফিস", [])
        replies = [r["assistant"] for r in recalled]
        self.assertIn("জ্বী বস, মনে রাখলাম আপনার অফিস মিরপুর ১০-এ।", replies)
        self.assertIn("সম্পন্ন 109", replies)

    def test_env_lifetime_memory_flag_and_search_tool(self) -> None:
        with patch.dict(os.environ, {"LIFETIME_MEMORY_ENABLED": "true"}):
            st = AssistantState(self.db_path)
            self.assertTrue(st.preferences()["remember"])
            rev = st.preferences()["revision"]
            st.save_turn("আগামীকাল সকাল ১০টায় মিটিং", "বস, মিটিংটি সেভ করে রাখলাম।", rev)
            vt = VoiceToolRegistry(self.settings, self.db)
            res = vt.search_and_analyze_lifetime_memory("মিটিং")
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["matching_conversations"]), 1)
            self.assertIn("মিটিংটি সেভ", res["matching_conversations"][0]["assistant"])


if __name__ == "__main__":
    unittest.main()
