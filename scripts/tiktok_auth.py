"""Obtain the TikTok refresh token once per account (Login Kit, PKCE, redirect to localhost).

    python scripts/tiktok_auth.py --lang vi [--port 8765]

Needs TIKTOK_CLIENT_KEY / TIKTOK_CLIENT_SECRET in .env and the redirect URI
`http://localhost:<port>/callback` registered in the app on developers.tiktok.com (Login Kit).
Sign in with the TikTok account for that language, then paste the printed line into .env.
Scopes: user.info.basic, video.publish, video.list (matching publish/tiktok.py and observe/tiktok_poll.py).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import secrets
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from storyforge.core.config import ConfigError, load_publish, load_settings

SCOPES = "user.info.basic,video.publish,video.list"
AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def wait_for_code(port: int, expect_state: str) -> str:
    got: dict = {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            q = parse_qs(urlparse(self.path).query)
            if q.get("state", [""])[0] != expect_state:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"wrong state")
                return
            got["code"] = q.get("code", [""])[0]
            got["error"] = q.get("error_description", [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h2>Done — go back to the terminal.</h2>".encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", port), H)
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()
    t.join(timeout=300)
    srv.server_close()
    if got.get("error"):
        raise ConfigError(f"TikTok refused: {got['error']}")
    if not got.get("code"):
        raise ConfigError("no code received within 5 minutes")
    return got["code"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", required=True, choices=["vi", "en"])
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    s = load_settings()
    s.require("tiktok_client_key", "tiktok_client_secret")
    env_name = load_publish().tiktok.accounts[args.lang].refresh_token_env

    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(16)
    redirect = f"http://localhost:{args.port}/callback"
    url = AUTH_URL + "?" + urlencode({
        "client_key": s.tiktok_client_key, "scope": SCOPES, "response_type": "code",
        "redirect_uri": redirect, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    print(f"Open a browser and sign in with the TikTok {args.lang} account. If it does not open by itself:\n{url}\n")
    webbrowser.open(url)
    code = wait_for_code(args.port, state)

    r = httpx.post(TOKEN_URL, data={
        "client_key": s.tiktok_client_key, "client_secret": s.tiktok_client_secret,
        "code": code, "grant_type": "authorization_code", "redirect_uri": redirect, "code_verifier": verifier,
    }, timeout=30)
    data = r.json() if r.content else {}
    if r.status_code != 200 or "refresh_token" not in data:
        raise ConfigError(f"exchanging the code failed: HTTP {r.status_code} {data}")
    print(f"\nAccount: open_id={data.get('open_id')} · scope={data.get('scope')}")
    print(f"The refresh token expires after {data.get('refresh_expires_in', '?')} seconds — the code refreshes the access token by itself.")
    print(f"\nPaste into .env:\n{env_name}={data['refresh_token']}\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)
