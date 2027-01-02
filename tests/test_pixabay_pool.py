"""No external traffic. Exercise the real request path, persistence and reset clock."""
import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests
from config.settings import Settings
from modules.pixabay import Pixabay, Unavailable
from modules.media_engine import StockClient
from modules.integration_status import _probe
from modules.bangla_studio import verify_neural


def reply(code, headers=None, hits=None):
    return SimpleNamespace(status_code=code,headers=headers or {},text="",
                           json=lambda:{"hits": hits if hits is not None else [{"id":55}]})


class PoolTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name)/"worker.db"
        self.cfg = Settings(db_path=self.db,pixabay_api_key="primary-secret",
                            pixabay_api_keys="backup-secret,primary-secret; backup-secret")
        self.keys = self.cfg.all_pixabay_keys()
        self.pool = Pixabay(self.keys,self.db)
        request = patch("modules.pixabay.requests.get")
        self.get = request.start()
        self.addCleanup(request.stop)

    def calls(self):
        return [c.kwargs["params"]["key"] for c in self.get.call_args_list]

    def test_same_query_rollover_cache_and_restart(self):
        self.assertEqual(len(self.keys),2)
        self.get.side_effect=[reply(429,{"X-RateLimit-Reset":"35","Retry-After":"25"}),
                              reply(200,{"X-RateLimit-Remaining":"88"}),reply(200),reply(200)]
        with patch("modules.pixabay.time.time",return_value=1000) as clock:
            self.assertEqual(self.pool.search("river"),[{"id":55}])
            p = Pixabay(self.keys,self.db)
            self.assertEqual(p.status()[0]["retry_seconds"],35)
            self.assertEqual(p.status()[1]["remaining"],88)
            self.assertEqual(p.search("river"),[{"id":55}])
            p.search("lake")
            clock.return_value+=36
            p.search("sea")
            self.assertEqual(self.calls(),[self.keys[0],self.keys[1],self.keys[1],self.keys[0]])
            self.assertEqual(self.get.call_args_list[0].kwargs["params"]["q"],
                             self.get.call_args_list[1].kwargs["params"]["q"])
            self.assertNotIn("secret",json.dumps(p.status()))
            self.assertNotIn(b"secret",p.path.read_bytes())

    def test_last_allowed_response_then_wait_and_auto_recover(self):
        self.get.side_effect=[reply(200,{"x-ratelimit-remaining":"0","x-ratelimit-reset":"70"}),
                              reply(429,{"retry-after":"7"}),reply(200)]
        with patch("modules.pixabay.time.time",return_value=1000) as clock:
            self.assertTrue(self.pool.search("a"))
            for _ in range(2):
                with self.assertRaises(Unavailable) as exc:
                    self.pool.search("b")
                self.assertEqual(exc.exception.seconds,7)
            self.assertEqual(self.get.call_count,2)
            clock.return_value+=8
            self.assertTrue(self.pool.search("b"))
            self.assertEqual(self.calls(),[self.keys[0],self.keys[1],self.keys[1]])

    def test_cache_expires_and_handles_concurrent_workers(self):
        def respond(*args,**kwargs):
            time.sleep(.08)
            return reply(200)
        self.get.side_effect=respond
        with ThreadPoolExecutor(4) as pool:
            results=list(pool.map(lambda _:Pixabay(self.keys,self.db).search("river"),range(4)))
        self.assertEqual(results,[[{"id":55}]]*4)
        self.assertEqual(self.get.call_count,1)
        with patch("modules.pixabay.time.time",return_value=time.time()+86401):
            self.pool.search("river")
        self.assertEqual(self.get.call_count,2)

    def test_diagnostics_and_render_share_cooldown(self):
        self.get.side_effect=[reply(403),reply(200),reply(200,hits=[])]
        self.assertEqual(_probe("pixabay",self.keys,self.db),"connected")
        client=StockClient(pixabay_key=self.keys,db_path=self.db)
        self.assertIsNone(client.fetch("river","","landscape",self.db.parent/"clip.mp4"))
        self.assertEqual(self.calls(),[self.keys[0],self.keys[1],self.keys[1]])

    @patch("modules.pixabay.time.sleep")
    def test_retry_dns_without_rotating(self, sleep):
        import socket
        error = requests.ConnectionError()
        error.__cause__ = socket.gaierror()
        self.get.side_effect = [error, error, reply(200)]
        self.assertTrue(self.pool.search("river"))
        self.assertEqual(self.calls(), [self.keys[0]]*3)
        self.assertEqual(sleep.call_count, 2)

    @patch("modules.pixabay.time.sleep")
    def test_dns_outage_does_not_disable_keys(self, sleep):
        import socket
        error = requests.ConnectionError()
        error.__cause__ = socket.gaierror()
        self.get.side_effect = error
        with self.assertRaises(Unavailable) as caught:
            self.pool.search("river")
        self.assertEqual(caught.exception.state, "dns_error")
        self.assertEqual(self.calls(), [self.keys[0]]*3)
        self.assertEqual([r["state"] for r in self.pool.status()], ["unverified"]*2)

    def test_speech_recovers_with_new_stream(self):
        import asyncio, socket
        from unittest.mock import AsyncMock
        from modules.media_connection import save_speech
        with patch("edge_tts.Communicate") as client, patch("asyncio.sleep",new_callable=AsyncMock):
            save = AsyncMock(side_effect=[socket.gaierror(), None])
            client.return_value.save = save
            asyncio.run(save_speech("নদী", "bn-BD-NabanitaNeural", "+0%", "voice.mp3", "words"))
            self.assertEqual(client.call_count, 2)
            self.assertEqual(save.await_count, 2)

    def test_network_error_is_sanitized(self):
        self.get.side_effect=requests.ConnectionError("private key primary-secret")
        with self.assertRaises(Unavailable) as exc:
            self.pool.search("lake")
        self.assertNotIn("secret",str(exc.exception))
        self.assertEqual(exc.exception.state,"network_error")
        self.assertEqual(self.get.call_count,1)

    def test_neural_probe_checks_audio_and_timing(self):
        def synth(text,voice,folder,timeout):
            clip=folder/"voice.mp3"
            marks=folder/"voice.words"
            clip.write_bytes(b"test-only")
            marks.write_text("\n".join(json.dumps(dict(type="WordBoundary",text=w,
                offset=i*3500000,duration=3000000)) for i,w in enumerate(text.split())))
            return clip,marks
        with patch("modules.bangla_studio.neural",side_effect=synth), \
             patch("modules.narration_quality.clean_pcm",return_value=bytes(3*96000)):
            self.assertEqual(verify_neural("bn-BD-NabanitaNeural"),(b"test-only",3.0))
