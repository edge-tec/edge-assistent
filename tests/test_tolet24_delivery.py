"""Exercise real webhook handlers and rental replies with isolated storage and fake upstreams."""
import hashlib
import hmac
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from tests.support import app
from config.settings import Settings
from modules.tolet24_assistant import ToLet24Client


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cfg = Settings(db_path=Path(temp.name)/"test.db", dry_run=False,
            fb_page_id="123", fb_page_access_token="fake-token", meta_app_secret="meta-test",
            meta_webhook_verify_token="verify-test", tolet24_webhook_secret="rental-test",
            gemini_api_key="", tolet24_api_base="https://test.invalid/edge-api",
            tolet24_env="production", tolet24_fb_assistant=True, tolet24_api_key="test-key",
            tolet24_search_url="", tolet24_knowledge_url="")
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        def start(ctx):
            self.addCleanup(ctx.stop)
            return ctx.start()
        start(patch.dict("os.environ", {"GEMINI_API_KEY":"","TOLET24_SEARCH_URL":""}))
        for mod in ("api.fb_webhook","config.settings"):
            start(patch(mod+".live_settings",return_value=self.cfg))
        start(patch("api.fb_webhook.time.sleep"))
        start(patch("modules.ai_failover.MultiProviderFailoverEngine.run_chat_with_tools",return_value=None))
        self.get = start(patch("requests.get"))
        self.post = start(patch("requests.post"))
        self.post.return_value.status_code = 200
        self.post.return_value.json.return_value = {"id":"reply-id","message_id":"dm-id"}
        self.item = {"id":"42","area":"Mirpur","rent":12000,"phone":"01712345678"}
        self.get.return_value.json.return_value = {"listings":[self.item]}

    def test_invalid_signed_payloads(self):
        for rental in (False, True):
            for payload in (b"{", [], None):
                self.assertEqual(self.signed(payload, rental).status_code, 400)
        for entry in (None, {"messaging": [1]}, {"changes": [{"field":"feed", "value":"bad"}]}):
            self.assertEqual(self.signed({"entry":[entry]}).status_code, 400)
        self.post.assert_not_called()
        self.assertFalse(self.cfg.db_path.exists())

    def signed(self, payload, rental=False):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        secret = self.cfg.tolet24_webhook_secret if rental else self.cfg.meta_app_secret
        signature = "sha256="+hmac.new(secret.encode(),body,hashlib.sha256).hexdigest()
        header = "X-Tolet24-Signature" if rental else "X-Hub-Signature-256"
        return self.client.post("/webhook/tolet24" if rental else "/webhook",content=body,
                                headers={header:signature,"Content-Type":"application/json"})

    def test_meta_challenge(self):
        query = {"hub.mode":"subscribe","hub.challenge":"01234","hub.verify_token":"verify-test"}
        res = self.client.get("/webhook",params=query)
        self.assertEqual(res.content,b"01234")
        self.assertTrue(res.headers["content-type"].startswith("text/plain"))
        query["hub.verify_token"] = "wrong"
        self.assertEqual(self.client.get("/webhook",params=query).status_code,403)

    def test_comment_and_dm(self):
        text = "Mirpur এ বাসা চাই"
        event = {"object":"page","entry":[{"id":"123","changes":[{"field":"feed","value":{
            "from":{"id":"456"},"item":"comment","verb":"add","comment_id":"789","message":text}}],
            "messaging":[{"sender":{"id":"456"},"message":{"mid":"m1","text":text}}]}]}
        self.assertEqual(self.signed(event).json()["queued"],2)
        self.assertEqual(self.get.call_count,2)
        for call in self.get.call_args_list:
            self.assertEqual(call.args[0],"https://test.invalid/edge-api/api/v1/listings/search")
            self.assertEqual(call.kwargs["headers"]["X-API-Key"],"test-key")
        comment, dm = self.post.call_args_list
        self.assertTrue(comment.args[0].endswith("/789/comments"))
        self.assertTrue(dm.args[0].endswith("/123/messages"))
        self.assertEqual(dm.kwargs["json"]["recipient"],{"id":"456"})
        for reply in (comment.kwargs["data"]["message"],dm.kwargs["json"]["message"]["text"]):
            self.assertIn("https://tolet24.com/tolet/42",reply)
            self.assertNotIn(self.item["phone"],reply)
        self.signed(event)
        self.assertEqual(self.post.call_count,2)

    def test_echo_and_self_comment(self):
        entry = {"changes":[{"field":"feed","value":{"from":{"id":"123"},"item":"comment",
                 "verb":"add","comment_id":"789","message":"test"}}],
                 "messaging":[{"sender":{"id":"456"},"message":{"mid":"echo","is_echo":True,"text":"test"}}]}
        self.assertEqual(self.signed({"entry":[entry]}).json()["queued"],0)
        self.post.assert_not_called()

    def test_listing_formats(self):
        client = ToLet24Client("https://test.invalid")
        for payload in ([self.item],{"data":[self.item]},{"results":[self.item]}):
            self.get.return_value.json.return_value = payload
            result = client.search_listings(area="Mirpur",max_rent=15000,limit=1)
            self.assertEqual(result["count"],1)
            self.assertEqual(self.get.call_args.kwargs["params"]["max_rent"],15000)
        self.get.return_value.json.return_value = {"success":False}
        self.assertIn("error",client.search_listings(limit=1))

    def test_rental_delivery(self):
        with patch("api.server.invalidate_tolet24_catalog_cache") as invalidate:
            res = self.client.post("/webhook/tolet24",content=b"{}",headers={"X-Tolet24-Signature":"sha256=bad"})
            self.assertEqual(res.status_code,403)
            invalidate.assert_not_called()
            self.assertEqual(self.signed({"event":"listing.updated"},True).json()["status"],"received")
            invalidate.assert_called_once()
        with sqlite3.connect(self.cfg.db_path) as db:
            self.assertEqual(db.execute("SELECT event_name FROM tolet24_webhook_events").fetchall(),[("listing.updated",)])
