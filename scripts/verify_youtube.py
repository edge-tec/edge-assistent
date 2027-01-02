"""Interactive Mac setup for an installed Google client, then a private upload check."""
from pathlib import Path
import subprocess
import time

from config.settings import live_settings
from modules.youtube_probe import checked_token, private_upload_check, save_secret
from scripts.auth_youtube import authenticate_youtube


def main():
    cfg = live_settings()
    print("YouTube · Private upload verification")
    print("One 6-second generated test pattern will be uploaded privately, even during Dry Run.")
    if not cfg.youtube_token_file.is_file():
        from modules.youtube_connect import read_oauth_client_summary
        path = cfg.youtube_client_secrets_file
        if read_oauth_client_summary(path)["client_type"] != "installed":
            print("Select your YouTube project's Google Desktop app OAuth JSON file.")
            selection = subprocess.run(["osascript","-e",
                'POSIX path of (choose file with prompt "Choose YouTube Desktop OAuth JSON" of type {"json"})'],
                capture_output=True,text=True,check=True)
            path = Path(selection.stdout.strip())
        authenticate_youtube(path,cfg.youtube_token_file,expected_channel=cfg.youtube_channel_id)
        if not cfg.youtube_client_secrets_file.exists():
            save_secret(cfg.youtube_client_secrets_file,path.read_bytes())
    from google.oauth2.credentials import Credentials
    from modules.youtube_connect import _persist_env_updates
    info = checked_token(Credentials.from_authorized_user_file(str(cfg.youtube_token_file)),cfg.youtube_channel_id)
    if not cfg.youtube_channel_id:
        _persist_env_updates({"YOUTUBE_CHANNEL_ID":info["channel_id"]})
        cfg = live_settings()
    print("Channel verified:",info["title"],info["channel_id"])
    for _ in range(12):
        result = private_upload_check(cfg)
        if result["verified"]:
            print("Verified private upload: https://youtu.be/"+result["id"])
            return 0
        print("YouTube processing:",result["id"])
        time.sleep(10)
    print("Not yet verified. Open this command again to check the same upload.")
    return 2


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print("Verification incomplete:",type(exc).__name__)
        print("Check the Desktop OAuth client, YouTube Data API access and selected channel.")
        print("Check YouTube Studio before repeating any unconfirmed upload.")
        raise SystemExit(1) from None
