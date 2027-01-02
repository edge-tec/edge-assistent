import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from config.settings import Settings
from modules.youtube_probe import checked_token, private_upload_check, save_secret


class PrivateYouTube(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.cfg = Settings(db_path=root/"ops.db",youtube_token_file=root/"token.json",
                            youtube_channel_id="target",dry_run=True)
        save_secret(self.cfg.youtube_token_file,"{}")
        self.yt = MagicMock()
        for mock in (patch("modules.youtube_probe._client",return_value=self.yt),
                     patch("modules.youtube_probe.test_clip",side_effect=lambda p:p.write_bytes(b"sample"))):
            mock.start()
            self.addCleanup(mock.stop)
        self.insert = self.yt.videos.return_value.insert
        self.insert.return_value.execute.return_value={"id":"video"}
        self.item = {"id":"video","snippet":{"channelId":"target"},
                     "status":{"privacyStatus":"private","uploadStatus":"processed"}}
        self.yt.videos.return_value.list.return_value.execute.return_value={"items":[self.item]}

    def test_private_only_verified_and_deduplicated(self):
        self.assertTrue(private_upload_check(self.cfg)["verified"])
        self.assertTrue(private_upload_check(self.cfg)["verified"])
        self.insert.assert_called_once()
        self.assertEqual(self.insert.call_args.kwargs["body"]["status"]["privacyStatus"],"private")
        self.assertFalse(self.insert.call_args.kwargs["notifySubscribers"])
        self.assertTrue(self.cfg.dry_run)

    def test_unknown_upload_not_repeated(self):
        self.insert.return_value.execute.side_effect=TimeoutError
        with self.assertRaises(TimeoutError):
            private_upload_check(self.cfg)
        with self.assertRaises(RuntimeError):
            private_upload_check(self.cfg)
        self.insert.assert_called_once()

    def test_mismatch_and_processing(self):
        self.item["status"]["uploadStatus"]="uploaded"
        self.assertFalse(private_upload_check(self.cfg)["verified"])
        self.item["snippet"]["channelId"]="other"
        with self.assertRaises(ValueError):
            private_upload_check(self.cfg)
        self.insert.assert_called_once()

    def test_token_and_identity(self):
        creds=MagicMock(refresh_token="test",granted_scopes=["https://www.googleapis.com/auth/youtube.upload"])
        with patch("modules.youtube_connect._fetch_authenticated_channel_info",return_value={"channel_id":"wrong"}):
            with self.assertRaises(ValueError):
                checked_token(creds,"target")
        creds.granted_scopes=[]
        with self.assertRaises(ValueError):
            checked_token(creds,"target")
        self.assertEqual(self.cfg.youtube_token_file.stat().st_mode & 0o777,0o600)
