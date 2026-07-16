#!/usr/bin/env python3
"""youtube_auth_setup — ONE-TIME interactive setup for the YouTube comment integration.

Prerequisite (Google Cloud Console — only you can do this, it needs your Google account):
  1. console.cloud.google.com -> pick or create a project
  2. APIs & Services -> Library -> enable "YouTube Data API v3"
  3. APIs & Services -> OAuth consent screen -> User type "External" -> Testing mode is
     enough (no Google review needed as long as your own account is a listed test user —
     add it under Audience -> Test users)
  4. APIs & Services -> Credentials -> + Create Credentials -> OAuth client ID ->
     Application type "Desktop app" -> create -> copy the Client ID + Client Secret

Then, once, locally:
    python3 youtube_auth_setup.py <CLIENT_ID> <CLIENT_SECRET>

Opens the Google consent screen in your browser, runs a local HTTP listener for the
redirect (localhost only, no external traffic), exchanges the authorization code for a
token pair, resolves your own channel id (channels.list mine=true), and writes
YOUTUBE_ENV (default ~/.config/youtube/.env, chmod 600). The script then exits —
comment_bot only needs this once.

Gotcha worth knowing up front: pick the Google account that actually OWNS the channel
(YouTube Studio -> Settings -> Permissions shows the real owner) — the account picker
during consent can otherwise let you authorize the wrong identity, and channels.list will
silently return zero channels for it.

HTTP goes through curl, not urllib, for the same reason as youtube_comments.py: python.org
installs often lack SSL root certificates.
"""
import json
import os
import subprocess
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ENV_PATH = Path(os.environ.get("YOUTUBE_ENV", Path.home() / ".config" / "youtube" / ".env"))
REDIRECT_PORT = int(os.environ.get("YOUTUBE_AUTH_PORT", 8731))
REDIRECT_URI = f"http://localhost:{REDIRECT_PORT}/"
SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"

_result = {}


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        _result["code"] = q.get("code", [None])[0]
        _result["error"] = q.get("error", [None])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        msg = "Authorized — you can close this tab." if _result["code"] \
            else f"Error: {_result['error']}"
        self.wfile.write(f"<html><body style='font-family:sans-serif'>{msg}</body></html>".encode())

    def log_message(self, *a):
        pass       # no access log on stdout


def main():
    if len(sys.argv) != 3:
        sys.exit("usage: youtube_auth_setup.py <CLIENT_ID> <CLIENT_SECRET>")
    client_id, client_secret = sys.argv[1], sys.argv[2]

    url = f"{AUTH_URL}?{urllib.parse.urlencode({'client_id': client_id, 'redirect_uri': REDIRECT_URI, 'response_type': 'code', 'scope': SCOPE, 'access_type': 'offline', 'prompt': 'consent'})}"
    print(f"Opening in your browser (if it doesn't open automatically):\n{url}\n")
    webbrowser.open(url)

    server = HTTPServer(("localhost", REDIRECT_PORT), _Handler)
    print("Waiting for authorization in the browser …")
    while "code" not in _result:
        server.handle_request()
    if not _result.get("code"):
        sys.exit(f"No authorization received — cancelled or denied ({_result.get('error')}).")

    data = urllib.parse.urlencode({
        "client_id": client_id, "client_secret": client_secret, "code": _result["code"],
        "grant_type": "authorization_code", "redirect_uri": REDIRECT_URI})
    p = subprocess.run(["curl", "-sS", "-X", "POST", TOKEN_URL, "-d", data],
                       capture_output=True, text=True, timeout=30)
    tok = json.loads(p.stdout)
    if "refresh_token" not in tok:
        sys.exit(f"No refresh_token in the response ({tok}) — likely authorized before. "
                 "Revoke this app's access under your Google account's security settings "
                 "(Third-party access) and run this script again.")

    p = subprocess.run(
        ["curl", "-sS", "https://www.googleapis.com/youtube/v3/channels?part=id&mine=true",
         "-H", f"Authorization: Bearer {tok['access_token']}"],
        capture_output=True, text=True, timeout=30)
    chan = json.loads(p.stdout)
    if not chan.get("items"):
        sys.exit(f"channels.list(mine=true) returned no channel ({chan}) — wrong Google "
                 "account selected during consent? See the docstring gotcha above.")
    channel_id = chan["items"][0]["id"]

    ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    ENV_PATH.write_text(
        f"CLIENT_ID={client_id}\nCLIENT_SECRET={client_secret}\n"
        f"REFRESH_TOKEN={tok['refresh_token']}\nCHANNEL_ID={channel_id}\n")
    ENV_PATH.chmod(0o600)
    print(f"✅ Done. Wrote {ENV_PATH} (channel id {channel_id}).")
    print("   Test: python3 youtube_comments.py fetch")


if __name__ == "__main__":
    main()
