"""Unit tests for strict 1-reply-only Facebook deduplication, merged DM handling, and full ToLet24 listing details."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from config.settings import Settings
from database.community_db import CommunityDB
from modules.fb_auto_poller import FacebookAutoPoller
from modules.tolet24_assistant import _format_listing_links_block


class FacebookAutopilotDedupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "fb_test.db"
        self.settings = Settings(
            db_path=self.db_path,
            dry_run=False,
            fb_page_id="PAGE_123",
            fb_page_access_token="tok_page",
        )
        self.db = CommunityDB(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_comment_already_replied_on_facebook_is_strictly_skipped(self) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        poller = FacebookAutoPoller(self.settings)

        fake_feed = [{
            "id": "post_1",
            "comments": {
                "data": [{
                    "id": "cmt_already_done",
                    "message": "Mirpur e basa hobe?",
                    "from": {"id": "USER_1", "name": "Rahim"},
                    "created_time": now_iso,
                    "comments": {"data": [{"from": {"id": "PAGE_123", "name": "ToLet24"}}]},
                }]
            },
        }]

        def fake_items(stats, *, url=None, params=None, initial=None):
            if initial is not None:
                return iter(initial.get("data", []))
            if url and url.endswith("/feed"):
                return iter(fake_feed)
            return iter([])

        with patch.object(poller, "_items", side_effect=fake_items), \
             patch("modules.fb_auto_poller.process_facebook_event") as mock_proc:
            stats = poller.poll_once()

        mock_proc.assert_not_called()
        self.assertEqual(stats["comments_replied"], 0)
        self.assertEqual(stats["skipped"], 1)
        self.assertTrue(self.db.is_already_replied("cmt_already_done"))

    def test_messenger_dm_with_updated_time_replied_exactly_once_across_polls(self) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        poller = FacebookAutoPoller(self.settings)

        fake_convos = [{
            "id": "conv_1",
            "updated_time": now_iso,
            "messages": {
                "data": [
                    {"id": "mid_1", "message": "মিরপুরে বাসা চাই", "from": {"id": "USER_9", "name": "Karim"}, "created_time": now_iso},
                ]
            },
        }]

        def fake_items(stats, *, url=None, params=None, initial=None):
            if initial is not None:
                return iter(initial.get("data", []))
            if url and url.endswith("/conversations"):
                return iter(fake_convos)
            return iter([])

        def fake_proc(**kwargs):
            self.db.log_interaction("facebook", "dm", kwargs["external_id"], kwargs["user_text"], "Reply sent")
            return {"status": "replied"}

        with patch.object(poller, "_items", side_effect=fake_items), \
             patch("modules.fb_auto_poller.process_facebook_event", side_effect=fake_proc) as mock_proc:
            stats1 = poller.poll_once()
            stats2 = poller.poll_once()

        self.assertEqual(mock_proc.call_count, 1)
        self.assertEqual(stats1["dms_replied"], 1)
        self.assertEqual(stats2["dms_replied"], 0)
        self.assertTrue(self.db.is_already_replied("mid_1"))

    def test_full_tolet24_listing_details_and_community_stats(self) -> None:
        text = _format_listing_links_block([{
            "title": "Mirpur 10 Family Flat",
            "area": "Mirpur 10, Dhaka",
            "rent_bdt": 14000,
            "bedroom": 2,
            "tenant_type": "Family",
            "floor": "4th",
            "size_sqft": 950,
            "amenities": ["Lift", "Gas", "Parking"],
            "url": "https://tolet24.com/tolet/555",
        }])
        self.assertIn("Mirpur 10 Family Flat", text)
        self.assertIn("14000", text)
        self.assertIn("2 বেড", text)
        self.assertIn("Family", text)
        self.assertIn("950 sqft", text)
        self.assertIn("https://tolet24.com/tolet/555", text)

        self.db.log_interaction("facebook", "comment", "c1", "Hi", "Hello")
        self.db.log_interaction("facebook", "dm", "m1", "Mirpur", "Link")
        stats = self.db.get_facebook_stats()
        self.assertEqual(stats["total_comments_replied"], 1)
        self.assertEqual(stats["total_dms_replied"], 1)
        self.assertEqual(stats["total_interactions"], 2)


if __name__ == "__main__":
    unittest.main()
