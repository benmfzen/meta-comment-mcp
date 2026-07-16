#!/usr/bin/env python3
"""comment_mcp — MCP server (stdio) for the comment pipeline.

Wraps comment_bot (Instagram/Facebook via the Meta Graph API, YouTube via the YouTube
Data API v3 — optional, see youtube_comments.py) as MCP tools so any MCP client — Claude
Code, Claude Desktop, your own agent — can pull and classify comments without shelling out:

  fetch_comments        → raw unanswered comments (fast, no LLM)
  collect_and_classify  → full run: collect + classify/draft replies
                          + optionally append to the human review queue
  queue_status          → state of the review queue (open/approved/published)

Hand-rolled MCP (newline-delimited JSON-RPC over stdio, zero dependencies).
Register:  claude mcp add --scope user dbrb-comments -- python3 /path/to/comment_mcp.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comment_bot  # noqa: E402

TOOLS = [
    {"name": "fetch_comments",
     "description": "Pull unanswered comments from the configured Instagram account, "
                    "Facebook page's recent reels, and YouTube channel — raw, no "
                    "classification. Fast. YouTube only runs if YOUTUBE_ENV is set up "
                    "(youtube_auth_setup.py); otherwise it's skipped without error.",
     "inputSchema": {"type": "object", "properties": {
         "platforms": {"type": "array", "items": {"enum": ["instagram", "facebook", "youtube"]},
                       "description": "default: all three"},
         "media_window": {"type": "integer", "description": "how many recent posts per platform (default 25)"}},
         "additionalProperties": False}},
    {"name": "collect_and_classify",
     "description": "Full comment run: collect, classify (praise/question/rules/troll/other) "
                    "and draft replies (<150 chars, channel voice). Optionally writes the "
                    "human review queue. Takes a few minutes.",
     "inputSchema": {"type": "object", "properties": {
         "write_queue": {"type": "boolean", "description": "append to the review queue and mark comments as seen (default true)"}},
         "additionalProperties": False}},
    {"name": "queue_status",
     "description": "State of the review queue: open (⬜), approved (✅), published (📤), skipped (❌).",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "post_approved",
     "description": "Publish exactly the queue rows a human has set to ✅ (human-in-the-loop stays "
                    "intact). Use dry_run first to preview.",
     "inputSchema": {"type": "object", "properties": {
         "dry_run": {"type": "boolean", "description": "preview only (default true)"}},
         "additionalProperties": False}},
]


def t_fetch(args: dict):
    platforms = args.get("platforms") or ["instagram", "facebook", "youtube"]
    if args.get("media_window"):
        comment_bot.MEDIA_WINDOW = int(args["media_window"])
    out = []
    if "instagram" in platforms:
        out += comment_bot.fetch_ig()
    if "facebook" in platforms:
        out += comment_bot.fetch_fb()
    if "youtube" in platforms:
        out += comment_bot.fetch_yt()
    seen = comment_bot._state()["seen"]
    fresh = [c for c in out if c["id"] not in seen and c["text"].strip()]
    return {"total_unanswered": len(out), "new_since_last_run": len(fresh), "comments": out}


def t_collect(args: dict):
    write = args.get("write_queue", True)
    s = comment_bot._state()
    fresh = [c for c in comment_bot.fetch_ig() + comment_bot.fetch_fb() + comment_bot.fetch_yt()
             + comment_bot.fetch_followups(s)
             if c["id"] not in s["seen"] and c["text"].strip()]
    if not fresh:
        return {"new": 0, "items": []}
    items = comment_bot.classify(fresh)
    done = []
    for c in items:                                   # same guarded chain as the CLI
        if c.get("class") in ("factual", "question", "followup"):
            done.append(comment_bot.grounded_reply(c, s))
        elif c.get("class") == "troll":
            c["reply"] = ""
            done.append(c)
        else:
            done.append(comment_bot.light_reply(c, s))
    if write:
        comment_bot.write_queue(done)
        from datetime import datetime
        for c in fresh:
            s["seen"][c["id"]] = datetime.now().isoformat(timespec="seconds")
        comment_bot._save_state(s)
    from collections import Counter
    return {"new": len(fresh), "classes": dict(Counter(c.get("class", "?") for c in done)),
            "queue_written": write, "items": done}


def t_post(args: dict):
    import contextlib
    import io
    dry = args.get("dry_run", True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        comment_bot.post(dry=dry)
    return {"dry_run": dry, "log": buf.getvalue()}


def t_status(args: dict):
    q = comment_bot.QUEUE
    if not q.exists():
        return {"queue": "does not exist yet"}
    txt = q.read_text()
    return {"open": txt.count("| ⬜ |"), "approved": txt.count("| ✅ |"),
            "published": txt.count("| ✅📤 |"), "skipped": txt.count("| ❌ |"),
            "path": str(q)}


HANDLERS = {"fetch_comments": t_fetch, "collect_and_classify": t_collect,
            "queue_status": t_status, "post_approved": t_post}


def reply(id_, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": id_}
    if error:
        msg["error"] = {"code": -32000, "message": str(error)}
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            continue
        method, id_ = m.get("method"), m.get("id")
        params = m.get("params") or {}
        if method == "initialize":
            reply(id_, {"protocolVersion": params.get("protocolVersion", "2024-11-05"),
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "dbrb-comments", "version": "1.2.0"}})
        elif method == "tools/list":
            reply(id_, {"tools": TOOLS})
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if name not in HANDLERS:
                reply(id_, error=f"unknown tool: {name}")
                continue
            if not isinstance(args, dict):
                reply(id_, error="arguments must be an object")
                continue
            try:
                res = HANDLERS[name](args)
                reply(id_, {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}]})
            except Exception as e:
                reply(id_, {"content": [{"type": "text", "text": f"ERROR: {e}"}], "isError": True})
        elif method == "ping":
            reply(id_, {})
        elif id_ is not None:                      # unknown request method
            reply(id_, error=f"unknown method {method}")
        # notifications (initialized etc.) need no response


if __name__ == "__main__":
    main()
