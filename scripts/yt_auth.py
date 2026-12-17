"""Obtain the YouTube refresh token once per channel (run by hand, opens a browser).

    python scripts/yt_auth.py --lang vi

Needs YT_CLIENT_ID / YT_CLIENT_SECRET in .env (an OAuth client of type "Desktop app"). Sign
in with the account that manages the channel for that language, then paste the printed refresh token into .env
(YT_REFRESH_TOKEN_VI or _EN). Scopes: youtube.force-ssl + yt-analytics.readonly.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from storyforge.core.config import ConfigError, load_publish, load_settings

SCOPES = [
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", required=True, choices=["vi", "en"])
    args = ap.parse_args()
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as e:
        raise ConfigError("google-auth-oauthlib is missing — pip install -r requirements.txt") from e
    s = load_settings()
    s.require("yt_client_id", "yt_client_secret")
    env_name = load_publish().youtube.channels[args.lang].refresh_token_env

    flow = InstalledAppFlow.from_client_config(
        {"installed": {"client_id": s.yt_client_id, "client_secret": s.yt_client_secret,
                       "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                       "token_uri": "https://oauth2.googleapis.com/token"}},
        scopes=SCOPES,
    )
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    if not creds.refresh_token:
        raise ConfigError("Google did not return a refresh token — revoke the app permission at myaccount.google.com/permissions and run again")
    print(f"\nPaste into .env:\n{env_name}={creds.refresh_token}\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)
