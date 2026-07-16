#!/usr/bin/env python3
"""youtube_comments — YouTube Data API v3 comment fetch + reply, same item shape as fetch_ig/fetch_fb.

Why a separate module: YouTube needs OAuth2 (a user-consented, refreshable token), not a
long-lived page token like Meta. This holds the refresh token (minted once via
youtube_auth_setup.py) and trades it for a short-lived access token on demand.

Quota: commentThreads.list = 1 unit, comments.insert (reply) = 50 units — the default daily
quota (10,000 units) comfortably covers a single-channel comment loop.

HTTP goes through curl, not urllib: python.org installs often ship without SSL root
certificates (CERTIFICATE_VERIFY_FAILED), and curl uses the system trust store reliably.

Config: YOUTUBE_ENV (default ~/.config/youtube/.env, chmod 600) —
CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN, CHANNEL_ID. One-time setup: youtube_auth_setup.py
(interactive; mints the refresh token and resolves the channel id automatically).

    youtube_comments.py fetch    → show the newest unanswered top-level comments (debug)
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

ENV = Path(os.environ.get("YOUTUBE_ENV", Path.home() / ".config" / "youtube" / ".env"))
API = "https://www.googleapis.com/youtube/v3"
TOKEN_URL = "https://oauth2.googleapis.com/token"
FETCH_WINDOW = int(os.environ.get("YOUTUBE_FETCH_WINDOW", 100))  # newest threads, whole channel

_token_cache = {"access_token": None, "expires": 0.0}


def _env() -> dict:
    if not ENV.exists():
        raise RuntimeError(f"{ENV} missing — run youtube_auth_setup.py once.")
    return dict(ln.split("=", 1) for ln in ENV.read_text().splitlines()
                if "=" in ln and not ln.startswith("#"))


def _access_token() -> str:
    """Cached until 60s before expiry — one refresh call per run, typically."""
    if _token_cache["access_token"] and time.time() < _token_cache["expires"] - 60:
        return _token_cache["access_token"]
    env = _env()
    data = urllib.parse.urlencode({
        "client_id": env["CLIENT_ID"].strip(), "client_secret": env["CLIENT_SECRET"].strip(),
        "refresh_token": env["REFRESH_TOKEN"].strip(), "grant_type": "refresh_token"})
    p = subprocess.run(["curl", "-sS", "-X", "POST", TOKEN_URL, "-d", data],
                       capture_output=True, text=True, timeout=30)
    d = json.loads(p.stdout)
    if "access_token" not in d:
        raise RuntimeError(f"token refresh failed: {d}")
    _token_cache.update(access_token=d["access_token"],
                        expires=time.time() + d.get("expires_in", 3600))
    return d["access_token"]


def _get(path: str, **params) -> dict:
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    p = subprocess.run(["curl", "-sS", url, "-H", f"Authorization: Bearer {_access_token()}"],
                       capture_output=True, text=True, timeout=30)
    return json.loads(p.stdout)


def _post_json(path: str, body: dict) -> dict:
    url = f"{API}/{path}?part=snippet"
    p = subprocess.run(["curl", "-sS", "-X", "POST", url, "-d", json.dumps(body),
                        "-H", f"Authorization: Bearer {_access_token()}",
                        "-H", "Content-Type: application/json"],
                       capture_output=True, text=True, timeout=30)
    return json.loads(p.stdout)


def _video_titles(video_ids: set) -> dict:
    """videoId -> title, batched (<=50 ids/call, 1 quota unit) — feeds the `video` context
    field, same role it plays for fetch_ig/fetch_fb."""
    out = {}
    ids = list(video_ids)
    for i in range(0, len(ids), 50):
        d = _get("videos", part="snippet", id=",".join(ids[i:i + 50]))
        for v in d.get("items", []):
            out[v["id"]] = v.get("snippet", {}).get("title", "")
    return out


def fetch() -> list:
    """Newest unanswered top-level comments across the WHOLE channel — one API call via
    allThreadsRelatedToChannelId instead of the per-video loop IG/FB need. Skip rule:
    totalReplyCount > 0 (some reply already exists) — consistent with fetch_ig/fetch_fb,
    which skip on "any reply present", not just replies from us."""
    env = _env()
    threads, page_token, seen = [], None, 0
    while seen < FETCH_WINDOW:
        params = {"part": "snippet", "allThreadsRelatedToChannelId": env["CHANNEL_ID"].strip(),
                  "order": "time", "maxResults": min(100, FETCH_WINDOW - seen),
                  "textFormat": "plainText"}
        if page_token:
            params["pageToken"] = page_token
        d = _get("commentThreads", **params)
        items = d.get("items", [])
        threads += items
        seen += len(items)
        page_token = d.get("nextPageToken")
        if not page_token or not items:
            break
    out, video_ids = [], set()
    for t in threads:
        top = t["snippet"]["topLevelComment"]["snippet"]
        if t["snippet"].get("totalReplyCount", 0) > 0:
            continue
        video_ids.add(top["videoId"])
        out.append({"platform": "youtube", "id": t["snippet"]["topLevelComment"]["id"],
                    "user": top.get("authorDisplayName", "?"), "text": top.get("textOriginal") or "",
                    "_video_id": top["videoId"]})
    titles = _video_titles(video_ids) if video_ids else {}
    for c in out:
        c["video"] = (titles.get(c.pop("_video_id"), "") or "")[:60]
    return out


def fetch_replies(comment_id: str) -> list:
    """Replies under one top-level comment — used by fetch_followups()."""
    return _get("comments", part="snippet", parentId=comment_id, maxResults=50).get("items", [])


def reply(comment_id: str, text: str) -> dict:
    """comment_id = the top-level comment's id (== topLevelComment.id from fetch())."""
    return _post_json("comments", {"snippet": {"parentId": comment_id, "textOriginal": text}})


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "fetch"
    if cmd == "fetch":
        cs = fetch()
        print(f"{len(cs)} unanswered comments")
        for c in cs[:10]:
            print(f"  [{c['user']}] {c['text'][:80]!r}  (on: {c['video']!r})")
    else:
        sys.exit("usage: youtube_comments.py fetch")
