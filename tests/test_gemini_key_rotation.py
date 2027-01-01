"""Unit tests for multi-key Gemini API auto-rotation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import BaseModel

from config.settings import Settings
from modules import gemini_limits
from modules.gemini_client import GeminiBrain


class _MiniOut(BaseModel):
    answer: str


class GeminiKeyRotationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "rot.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_all_gemini_keys_deduplicates_primary_and_backups(self) -> None:
        cfg = Settings(
            db_path=self.db_path,
            gemini_api_key="AIzaKey1",
            gemini_api_keys="AIzaKey2, AIzaKey1\nAIzaKey3;AIzaKey2",
        )
        self.assertEqual(cfg.all_gemini_keys(), ["AIzaKey1", "AIzaKey2", "AIzaKey3"])

    def test_active_gemini_key_skips_cooled_down_key(self) -> None:
        cfg = Settings(
            db_path=self.db_path,
            gemini_api_key="key_cool_1",
            gemini_api_keys="key_fresh_2,key_fresh_3",
            gemini_model="gemini-3.5-flash-lite",
        )
        gemini_limits.note_limit("key_cool_1", "gemini-3.5-flash-lite", details="retry in 120s", path=self.db_path)
        self.assertEqual(cfg.active_gemini_key("gemini-3.5-flash-lite"), "key_fresh_2")

    def test_gemini_brain_rotates_on_rate_limit(self) -> None:
        brain = GeminiBrain(
            api_key="rot_key_a",
            api_keys=["rot_key_a", "rot_key_b"],
            model="gemini-3.5-flash-lite",
            db_path=self.db_path,
        )
        seen_keys: list[str] = []

        def fake_measured(fn, *, _key, _db_path=None, _route="", **kwargs):
            seen_keys.append(_key)
            if _key == "rot_key_a":
                raise gemini_limits.RateLimited(60)
            return SimpleNamespace(text='{"answer": "rotated_ok"}')

        with patch("modules.gemini_client.measured", side_effect=fake_measured):
            out = brain.generate_structured("hi", _MiniOut)
        self.assertEqual(out.answer, "rotated_ok")
        self.assertEqual(seen_keys, ["rot_key_a", "rot_key_b"])


if __name__ == "__main__":
    unittest.main()
