"""1-Click YouTube OAuth2 Login Helper — generates yt_token.json with Upload, Analytics & Comment scopes."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger("auth_youtube")

YOUTUBE_ALL_SCOPES: list[str] = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]


def authenticate_youtube(
    client_secrets_file: Path | str = "credentials/youtube_client_secrets.json",
    token_output_file: Path | str = "yt_token.json",
    open_browser: bool = True,
) -> Path:
    """
    Launch Google OAuth2 local-server consent flow and save a refreshable yt_token.json
    covering YouTube Upload, YouTube Analytics API v2, and YouTube Comment Replies.
    """
    secrets_path = Path(client_secrets_file)
    token_path = Path(token_output_file)

    if not secrets_path.exists():
        raise FileNotFoundError(
            f"YouTube client secrets file not found at '{secrets_path}'. "
            "Upload it in ⚙️ Settings & Keys or download it from Google Cloud Console."
        )

    logger.info("Starting Google OAuth2 flow for YouTube (Upload + Analytics + Comments)...")
    flow = InstalledAppFlow.from_client_secrets_file(str(secrets_path), scopes=YOUTUBE_ALL_SCOPES)
    creds = flow.run_local_server(
        port=0,
        access_type="offline",
        prompt="consent",
        open_browser=open_browser,
    )

    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    logger.info("Saved YouTube OAuth2 token successfully -> %s", token_path.resolve())
    return token_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="1-Click YouTube OAuth2 Login Helper.")
    parser.add_argument(
        "--secrets",
        type=Path,
        default=Path("credentials/youtube_client_secrets.json"),
        help="Path to downloaded Google OAuth client_secrets JSON.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("yt_token.json"),
        help="Destination path for saved yt_token.json.",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Print auth URL in terminal instead of opening a browser (for headless VPS).",
    )
    args = parser.parse_args(argv)

    try:
        out = authenticate_youtube(
            client_secrets_file=args.secrets,
            token_output_file=args.out,
            open_browser=not args.no_browser,
        )
        print(f"SUCCESS: YouTube OAuth token saved to {out}")
        return 0
    except Exception as exc:
        logger.error("YouTube OAuth failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
