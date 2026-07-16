#!/usr/bin/env python3
"""comment_bot — human-in-the-loop comment automation for Instagram & Facebook pages.

Pipeline (queue-first by design):
  collect → pull unanswered comments from your recent IG reels + FB page reels
            (Meta Graph API), classify them (praise/question/rules/troll/other)
            and draft replies in your channel's voice via an LLM batch call
            → append everything to a human review queue (markdown table).
  post    → publish ONLY the rows you approved (status set to ✅) —
            IG: POST /{comment_id}/replies · FB: POST /{comment_id}/comments.

Hard reply rules (baked into the prompt):
  • Always under 150 characters, friendly, human — no corporate voice.
  • Comments touching game rules/points ("rules" class) never get made-up numbers.
  • Trolls/bait get no reply at all (logged, skipped).

Safety: Graph API calls are throttled (fresh Meta apps get velocity-flagged fast),
state is idempotent (comment_data/state.json remembers seen + replied IDs).

Environment (see README): ~/.config/meta/.env with META_PAGE_TOKEN, META_PAGE_ID,
META_IG_USER_ID. Queue path via COMMENT_QUEUE (default ./comment-queue.md).

    comment_bot.py collect            → pull + classify + write queue
    comment_bot.py post               → publish approved (✅) rows
    comment_bot.py post --dry-run     → show what would be published
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE_DIR = HERE / "comment_data"
STATE = STATE_DIR / "state.json"
QUEUE = Path(os.environ.get("COMMENT_QUEUE", HERE / "comment-queue.md"))
ENV = Path(os.environ.get("META_ENV", Path.home() / ".config" / "meta" / ".env"))
GRAPH = "https://graph.facebook.com/v25.0"
MEDIA_WINDOW = 25          # how many recent posts per platform to watch
THROTTLE_S = 2             # seconds between Graph calls (velocity-flag insurance)

PERSONA = os.environ.get("COMMENT_PERSONA", (
    'You are the comment voice of the English Warhammer 40k channel "Da Big Red Button" '
    "(11th edition, Ork-flavoured brand, honest competitive tone, no corporate speak)."))

QUEUE_HEADER = """# Comment queue — review & approve

> Collected by comment_bot with drafted replies. **Set the status:**
> `⬜` = open · `✅` = approved (published on the next `comment_bot.py post`) ·
> `❌` = skip. You may edit the draft directly in the row — the cell content is what gets posted.
> Double-check `rules` comments (numbers!). Trolls are never answered (log only).

| Status | Date | Platform | User | Comment | Class | Draft reply | ID |
|---|---|---|---|---|---|---|---|
"""


def _llm(prompt: str, timeout_s: int = 240) -> str:
    """Headless call to the Claude Code CLI. Swap this for any LLM you prefer."""
    bin_ = os.environ.get("CLAUDE_BIN") or shutil.which("claude") or "claude"
    p = subprocess.run([bin_, "-p", prompt], capture_output=True, text=True, timeout=timeout_s)
    if p.returncode != 0:
        raise RuntimeError(f"claude -p failed: {(p.stderr or '')[:300]}")
    return p.stdout


def _env() -> dict:
    return dict(ln.split("=", 1) for ln in ENV.read_text().splitlines()
                if "=" in ln and not ln.startswith("#"))


_last_call = [0.0]


def _throttle():
    wait = THROTTLE_S - (time.time() - _last_call[0])
    if wait > 0:
        time.sleep(wait)


def _get(path: str, **params) -> dict:
    _throttle()
    params.setdefault("access_token", _env()["META_PAGE_TOKEN"].strip())
    url = f"{GRAPH}/{path}?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(url, timeout=30) as r:
        _last_call[0] = time.time()
        return json.loads(r.read())


def _post_api(path: str, **params) -> dict:
    _throttle()
    params.setdefault("access_token", _env()["META_PAGE_TOKEN"].strip())
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"{GRAPH}/{path}", data=data, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        _last_call[0] = time.time()
        return json.loads(r.read())


def _state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"seen": {}, "replied": {}}


def _save_state(s: dict):
    STATE_DIR.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, indent=1, ensure_ascii=False))


# ── Collection ───────────────────────────────────────────────────────────────────────────
def fetch_ig() -> list:
    env = _env()
    out = []
    media = _get(f"{env['META_IG_USER_ID'].strip()}/media",
                 fields="id,caption", limit=MEDIA_WINDOW).get("data", [])
    for m in media:
        d = _get(f"{m['id']}/comments",
                 fields="id,text,username,timestamp,like_count,replies{id}", limit=25)
        for c in d.get("data", []):
            if c.get("replies", {}).get("data"):      # already has a reply
                continue
            out.append({"platform": "instagram", "id": c["id"], "user": c.get("username", "?"),
                        "text": c.get("text") or "", "ts": c.get("timestamp", ""),
                        "video": (m.get("caption") or "")[:60]})
    return out


def fetch_fb() -> list:
    env = _env()
    out = []
    reels = _get(f"{env['META_PAGE_ID'].strip()}/video_reels",
                 fields="id,description", limit=MEDIA_WINDOW).get("data", [])
    for v in reels:
        d = _get(f"{v['id']}/comments",
                 fields="id,message,from,created_time,comment_count", limit=25)
        for c in d.get("data", []):
            if c.get("comment_count", 0) > 0:          # already has replies
                continue
            frm = (c.get("from") or {})
            if str(frm.get("id")) == env["META_PAGE_ID"].strip():   # own comment
                continue
            out.append({"platform": "facebook", "id": c["id"], "user": frm.get("name", "?"),
                        "text": c.get("message") or "", "ts": c.get("created_time", ""),
                        "video": (v.get("description") or "")[:60]})
    return out


# ── Classification + drafting (chunked LLM batch calls) ─────────────────────────────────
def _parse_array(text: str) -> list:
    """Fish the first JSON array out of the model output (tolerant to pre/post chatter)."""
    i, j = text.find("["), text.rfind("]")
    if i >= 0 and j > i:
        return json.loads(text[i:j + 1])
    raise ValueError("no JSON array in output")


def draft(comments: list, chunk: int = 20) -> list:
    out = []
    for k in range(0, len(comments), chunk):
        part = comments[k:k + chunk]
        try:
            out += _draft_chunk(part)
        except Exception as e:
            print(f"⚠️ draft chunk {k // chunk + 1} failed ({e}) — skipped")
    return out


def _draft_chunk(comments: list) -> list:
    blocks = [f"[{i}] ({c['platform']}, user {c['user']}, under video: \"{c['video']}\")\n{c['text']}"
              for i, c in enumerate(comments)]
    prompt = f"""{PERSONA}

For EACH comment below: classify it and draft a reply where appropriate.

HARD RULES:
- Replies ALWAYS under 150 characters, in English, warm and human. Emojis sparingly (🙏💚😄 ok).
- class: praise | question | rules | troll | other
  · praise = compliments/agreement → short warm reply
  · question = a question WITHOUT a rules/numbers core → answer helpfully if confident
  · rules = contains a game-rules/points/statline claim or question → draft WITHOUT making up
    any numbers (never invent!), e.g. agreement/interest/"gotta run da numbers".
  · troll = insults/bait → leave reply empty
- confidence 0-1: how confident you are the draft can go out as-is.

ONLY JSON: [{{"i": 0, "class": "...", "reply": "...", "confidence": 0.9}}]

{chr(10).join(blocks)}"""
    res = _parse_array(_llm(prompt, 240))
    out = []
    for r in res if isinstance(res, list) else []:
        try:
            c = dict(comments[int(r["i"])])
            c.update({"class": r.get("class", "other"), "reply": (r.get("reply") or "").strip()[:150],
                      "confidence": r.get("confidence", 0)})
            out.append(c)
        except Exception:
            continue
    return out


# ── Review queue ─────────────────────────────────────────────────────────────────────────
def _esc(s: str) -> str:
    return s.replace("|", "/").replace("\n", " ").strip()


def write_queue(items: list):
    if not QUEUE.exists():
        QUEUE.write_text(QUEUE_HEADER)
    with open(QUEUE, "a") as f:
        for c in items:
            status = "❌" if c["class"] == "troll" else "⬜"
            f.write(f"| {status} | {datetime.now().strftime('%d.%m. %H:%M')} | {c['platform'][:2]} "
                    f"| {_esc(c['user'])[:20]} | {_esc(c['text'])[:120]} | {c['class']} "
                    f"| {_esc(c['reply'])[:150]} | `{c['id']}` |\n")


def collect():
    s = _state()
    fresh = [c for c in fetch_ig() + fetch_fb()
             if c["id"] not in s["seen"] and c["text"].strip()]
    print(f"{len(fresh)} new unanswered comments")
    if not fresh:
        return
    drafted = draft(fresh)
    write_queue(drafted)
    for c in fresh:
        s["seen"][c["id"]] = datetime.now().isoformat(timespec="seconds")
    _save_state(s)
    from collections import Counter
    print("classes:", dict(Counter(c["class"] for c in drafted)))
    print(f"queue: {QUEUE}")


# ── Publishing (approved rows only) ──────────────────────────────────────────────────────
def post(dry: bool = False):
    if not QUEUE.exists():
        print("no queue"); return
    s = _state()
    lines = QUEUE.read_text().splitlines()
    posted = 0
    for n, ln in enumerate(lines):
        if not ln.startswith("| ✅"):
            continue
        cells = [x.strip() for x in ln.strip().strip("|").split("|")]
        if len(cells) < 8:
            continue
        platform, reply, cid = cells[2], cells[6], cells[7].strip("`")
        if cid in s["replied"] or not reply:
            continue
        if dry:
            print(f"WOULD reply [{platform}] to {cid}: {reply}"); posted += 1; continue
        try:
            if platform.startswith("in"):
                _post_api(f"{cid}/replies", message=reply)
            else:
                _post_api(f"{cid}/comments", message=reply)
            s["replied"][cid] = datetime.now().isoformat(timespec="seconds")
            lines[n] = ln.replace("| ✅ |", "| ✅📤 |", 1)
            posted += 1
            print(f"📤 [{platform}] {reply[:60]}")
        except Exception as e:
            print(f"⚠️ {cid}: {e}")
    if not dry:
        QUEUE.write_text("\n".join(lines) + "\n")
        _save_state(s)
    print(f"{posted} replies {'planned' if dry else 'published'}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "collect"
    if cmd == "collect":
        collect()
    elif cmd == "post":
        post(dry="--dry-run" in sys.argv)
    else:
        sys.exit("usage: comment_bot.py collect | post [--dry-run]")
