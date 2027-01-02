"""Offline Facebook delivery, verification and failover regression tests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from dotenv import dotenv_values
from tests.support import app
from api.fb_webhook import process_facebook_event
from config.settings import Settings
from database.community_db import CommunityDB
from modules.ai_failover import MultiProviderFailoverEngine, ProviderSpec
from modules.fb_auto_poller import FacebookAutoPoller
from modules.voice_tools import VoiceToolRegistry
from start_hostvra import ensure_meta_verify_token


def response(data):
    obj = Mock(status_code=200)
    obj.json.return_value = data
    return obj


class FacebookReliability(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = Path(tmp.name) / ".env"
        self.cfg = Settings(db_path=Path(tmp.name)/"test.db", dry_run=False,
                            fb_page_id="123", fb_page_access_token="fake")
        self.responder = Mock()
        self.responder.analyze.return_value = Mock(should_reply=True, reply_text="reply",
                                                   is_good_suggestion=False)

    def dm(self):
        return process_facebook_event("dm", "event", "viewer", "question", "user",
                                      self.cfg, CommunityDB(self.cfg.db_path), self.responder, False)

    def test_access_log_redacts_query(self):
        record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0,
            '%s - "%s %s HTTP/%s" %d',
            ("client", "GET", "/webhook?hub.verify_token=test&code=private", "1.1", 200), None)
        logging.getLogger("uvicorn.access").filter(record)
        self.assertEqual(record.getMessage(), 'client - "GET /webhook HTTP/1.1" 200')

    def test_concurrent_and_replayed(self):
        entered, finish = threading.Event(), threading.Event()
        def send(*args, **kwargs):
            entered.set()
            self.assertTrue(finish.wait(4))
            return response({"message_id":"sent"})
        with patch("requests.post", side_effect=send) as post, ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.dm)
            self.assertTrue(entered.wait(4))
            try:
                self.assertEqual(pool.submit(self.dm).result(3)["status"], "skipped")
            finally:
                finish.set()
            self.assertEqual(first.result()["status"], "replied")
            self.assertEqual(self.dm()["status"], "skipped")
            post.assert_called_once()
            self.responder.analyze.assert_called_once()
            self.assertEqual(self.responder.analyze.call_args.kwargs["author"], "User")

    def test_no_retry_after_ambiguous_send(self):
        with patch("requests.post", side_effect=TimeoutError) as post:
            self.assertEqual(self.dm()["status"], "review")
            self.assertEqual(self.dm()["status"], "skipped")
            post.assert_called_once()

    def test_release_before_dispatch(self):
        self.responder.analyze.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.dm()
        self.responder.analyze.side_effect = None
        with patch("requests.post", return_value=response({"message_id":"sent"})):
            self.assertEqual(self.dm()["status"], "replied")

    def test_stale_processing_owner(self):
        db = CommunityDB(self.cfg.db_path)
        original = db.claim_fb_reply("x")
        with db.connect() as conn:
            conn.execute("UPDATE fb_reply_claims SET updated=0")
        current = db.claim_fb_reply("x")
        self.assertTrue(current)
        self.assertFalse(db.begin_fb_dispatch("x", original))
        self.assertTrue(db.begin_fb_dispatch("x", current))
        with db.connect() as conn:
            conn.execute("UPDATE fb_reply_claims SET updated=0")
        self.assertIsNone(db.claim_fb_reply("x"))

    def test_dry_voice_and_poller(self):
        self.cfg.dry_run = True
        v = VoiceToolRegistry.__new__(VoiceToolRegistry)
        v.settings, v.triggered_actions = self.cfg, []
        with patch("requests.sessions.Session.request") as network:
            self.assertEqual(v.reply_to_facebook_comment("c","text")["status"], "dry_run")
            self.assertEqual(v.reply_to_facebook_messenger_dm("u","text")["status"], "dry_run")
            self.assertEqual(v.auto_reply_pending_facebook_comments_and_dms()["status"], "dry_run")
            FacebookAutoPoller(self.cfg).poll_once()
            network.assert_not_called()

    def test_auto_provision_and_preserve(self):
        key = "META_WEBHOOK_VERIFY_TOKEN"
        with patch.dict(os.environ, {key:""}):
            self.env.write_text("EXISTING=1\nMETA_WEBHOOK_VERIFY_TOKEN=\n")
            ensure_meta_verify_token(self.env)
            token = dotenv_values(self.env)[key]
            self.assertGreaterEqual(len(token), 32)
            self.assertEqual(token, os.environ[key])
            ensure_meta_verify_token(self.env)
            self.assertEqual(dotenv_values(self.env), {"EXISTING":"1",key:token})

    def test_paged_recovery_and_history_boundary(self):
        now = datetime.now(timezone.utc)
        def item(mid, sender="viewer", hours=0):
            return {"id":mid, "message":"hello", "from":{"id":sender},
                    "created_time":(now-timedelta(hours=hours)).isoformat()}
        def page(items, link=""):
            return {"data":items, "paging":{"next":"https://graph.facebook.com/"+link} if link else {}}
        pages = [
            page([{"comments":page([item("c1")],"morecomments")}],"moreposts"),
            page([item("c2")]),
            page([{"comments":page([item("c3"),item("old",hours=27)])}]),
            page([{"messages":page([item("new")],"moremsgs")}],"conversations"),
            page([item("older"),item("self","123"),item("answered")]),
            page([{"messages":page([item("other")])}]),
        ]
        with patch("requests.get",side_effect=[response(p) for p in pages]), patch(
                "modules.fb_auto_poller.process_facebook_event",return_value={"status":"replied"}) as send:
            stats = FacebookAutoPoller(self.cfg).poll_once()
            self.assertEqual([c.kwargs["external_id"] for c in send.call_args_list],
                             ["c1","c2","c3","older","new","other"])
            self.assertEqual((stats["comments_replied"],stats["dms_replied"]),(3,3))

    def test_cursor_survives_worker_restart(self):
        pages = [response({"data":[{"id":i}], "paging":{"next":f"https://graph.facebook.com/page?after={i}"}})
                 for i in range(1,6)]
        pages.extend([pages[0],response({"data":[{"id":6}]})])
        with patch("requests.get",side_effect=pages) as get:
            def scan():
                return [row["id"] for row in FacebookAutoPoller(self.cfg)._items(
                    {"errors":0},url="https://graph.facebook.com/feed",params={})]
            self.assertEqual(scan(), [1,2,3,4,5])
            self.assertEqual(scan(), [1,6])
            self.assertEqual(get.call_args.kwargs["params"]["after"],"5")

    def test_failover_stops_after_action(self):
        calls = []
        def action():
            calls.append(1)
            return "done"
        providers = [ProviderSpec(n,n,"https://example.invalid","mock","fake") for n in ("a","b")]
        call = {"id":"1","function":{"name":"action","arguments":"{}"}}
        reply = response({"choices":[{"message":{"role":"assistant","tool_calls":[call,call]}}]})
        with patch("modules.ai_failover.configured_failover_providers",return_value=providers), patch(
                "modules.ai_failover._HTTP_SESSION.post", side_effect=[reply, TimeoutError(), reply]) as post:
            result = MultiProviderFailoverEngine(self.cfg).run_chat_with_tools(
                "perform the example action", "test", [action], notify_switch=False)
            self.assertEqual(calls,[1])
            self.assertEqual(post.call_count,2)
            self.assertIn("অবস্থা",result[0])

    def test_failover_before_action_still_works(self):
        providers = [ProviderSpec(n,n,"https://example.invalid","mock","fake") for n in ("a","b")]
        reply = response({"choices":[{"message":{"content":"ok"}}]})
        with patch("modules.ai_failover.configured_failover_providers",return_value=providers), patch(
                "modules.ai_failover._HTTP_SESSION.post", side_effect=[TimeoutError(),reply]):
            self.assertEqual(MultiProviderFailoverEngine(self.cfg).run_chat_with_tools(
                "question", "test", notify_switch=False), ("ok","b"))
