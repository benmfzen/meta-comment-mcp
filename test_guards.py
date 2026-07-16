#!/usr/bin/env python3
"""Deterministic tests — run with: python3 test_guards.py (stdlib only, no network, no LLM).

Covers the review-critical invariants:
  · guard stack (quotes / numbers / keywords / style)
  · routing gates (auto is only reachable for zero-factual-surface praise)
  · THE posting invariant: no ✅ in the queue → no side effect, ever
  · idempotency: an already-replied ID is never posted twice
  · tolerance for garbage model output (_slice_array)
"""
import json
import os
import tempfile
from pathlib import Path

os.environ.setdefault("AUTO_SEND", "1")           # so route() gates are actually exercised
import comment_bot as cb

cb.AUTO_SEND = True
cb._env = lambda: {"META_PAGE_TOKEN": "test-token"}  # never touch the real ~/.config/meta/.env
fails = 0


def check(name, cond):
    global fails
    print(("PASS" if cond else "FAIL"), name)
    fails += 0 if cond else 1


FACTS = 'UNIT Mek, ability Mekaniak: "select one friendly ORKS VEHICLE model within 3\\"" ' \
        'and add 1 to the Hit roll. Points: 45.'

# ── guard stack ──────────────────────────────────────────────────────────────────────────
check("verbatim quote passes", cb.guard_check('Per the sheet: "add 1 to the Hit roll".', FACTS)["ok"])
check("paraphrased quote flagged", cb.guard_check('It says "adds one to nearby hits".', FACTS)["fake_quotes"])
check("backed number passes", cb.guard_check('45 points: "add 1 to the Hit roll".', FACTS)["ok"])
check("unbacked number flagged", cb.guard_check('60 points!', FACTS)["unbacked_numbers"] == ["60"])
check("em dash flagged", cb.guard_check("Nice one — really.", "")["style"])
check("en dash flagged", cb.guard_check("Nice one – really.", "")["style"])
check("'we' flagged", cb.guard_check("We think so too!", "")["style"])
check("'me' passes", not cb.guard_check("You got me, fair point.", "")["style"])
check("'our' inside quote is not a style hit",
      not cb.guard_check('The sheet says "our units gain 1"... wild.', 'x says "our units gain 1" ok')["style"])
check("sanitize kills dashes", "—" not in cb.style_sanitize("a — b – c"))

check("rookie phrase flagged", cb.guard_check("Might have to try that!", "")["style"])
check("expert phrasing passes", not cb.guard_check("That combo does real work.", "")["style"])

# ── routing gates ────────────────────────────────────────────────────────────────────────
check("troll → ignore", cb.route({"class": "troll"}) == "ignore")
check("ignore → ignore", cb.route({"class": "ignore"}) == "ignore")
check("factual → review", cb.route({"class": "factual", "confidence": 0.99, "reply": "hi"}) == "review")
check("followup → review", cb.route({"class": "followup", "confidence": 0.99, "reply": "hi"}) == "review")
check("high-conf clean praise → auto",
      cb.route({"class": "praise", "confidence": 0.9, "reply": "Love that, thanks!"}) == "auto")
check("low-conf praise → review",
      cb.route({"class": "praise", "confidence": 0.5, "reply": "Love that!"}) == "review")
check("praise with number → review",
      cb.route({"class": "praise", "confidence": 0.9, "reply": "All 3 of them rock!"}) == "review")
check("praise with quote → review",
      cb.route({"class": "praise", "confidence": 0.9, "reply": 'So "meta" of you honestly'}) == "review")
check("praise with dash → review",
      cb.route({"class": "praise", "confidence": 0.9, "reply": "Nice — love it"}) == "review")

# ── posting invariant: no ✅, no side effect ─────────────────────────────────────────────
calls = []
cb._post_api = lambda path, **kw: calls.append(path) or {}
with tempfile.TemporaryDirectory() as td:
    cb.QUEUE = Path(td) / "q.md"
    cb.STATE_DIR = Path(td)
    cb.STATE = Path(td) / "state.json"
    cb.QUEUE.write_text(cb.QUEUE_HEADER
        + "| ⬜ | d | in | u | c | praise | open reply | `id_open` |  |\n"
        + "| ❌ | d | in | u | c | troll |  | `id_skip` |  |\n"
        + "| ✅ | d | in | u | c | praise | approved reply | `id_go` |  |\n"
        + "| ✅📤 | d | fa | u | c | praise | already sent | `id_done` |  |\n"
        + "| ✅ | d | fa | u | c | praise | replied before | `id_prev` |  |\n")
    cb.STATE.write_text(json.dumps({"seen": {}, "replied": {"id_prev": {"ts": "x", "reply": "r",
                                                                        "platform": "fa"}},
                                    "recent_replies": []}))
    cb.POST_JITTER_S = "0-0"                           # no sleeping in tests
    cb.post(dry=False)
    check("only the ✅ row posts (exactly 1 call)", calls == ["id_go/replies"])
    check("queue stamped ✅📤", "| ✅📤 |" in cb.QUEUE.read_text().splitlines()[10])
    calls.clear()
    cb.post(dry=False)
    check("idempotent: second run posts nothing", calls == [])

# ── editor-formatted (padded) rows still work ───────────────────────────────────────────
calls = []
with tempfile.TemporaryDirectory() as td:
    cb.QUEUE = Path(td) / "q.md"
    cb.STATE = Path(td) / "state.json"
    cb.STATE_DIR = Path(td)
    cb.QUEUE.write_text(cb.QUEUE_HEADER
        + "| ✅      | d    | in   | u | c | praise | padded reply | `id_pad` |  |\n"
        + "| ✅📤    | d    | in   | u | c | praise | already sent | `id_sent` |  |\n")
    cb.STATE.write_text(json.dumps({"seen": {}, "replied": {}, "recent_replies": []}))
    cb.post(dry=False)
    check("padded ✅ row posts (Obsidian realignment)", calls == ["id_pad/replies"])
    check("padded ✅📤 never reposts", "id_sent/replies" not in calls)
    check("padded row got stamped", "✅📤" in [ln for ln in cb.QUEUE.read_text().splitlines() if "id_pad" in ln][0])

# ── drip: batch cap leaves the rest approved ────────────────────────────────────────────
calls = []
with tempfile.TemporaryDirectory() as td:
    cb.QUEUE = Path(td) / "q.md"
    cb.STATE = Path(td) / "state.json"
    cb.STATE_DIR = Path(td)
    cb.QUEUE.write_text(cb.QUEUE_HEADER + "".join(
        f"| ✅ | d | in | u | c | praise | reply {i} | `id_{i}` |  |\n" for i in range(5)))
    cb.STATE.write_text(json.dumps({"seen": {}, "replied": {}, "recent_replies": []}))
    cb.POST_BATCH_MAX = 2
    cb.post(dry=False)
    check("drip cap: only 2 of 5 posted", len(calls) == 2)
    check("drip: 3 rows stay approved", cb.QUEUE.read_text().count("| ✅ |") == 3)
    cb.POST_BATCH_MAX = 6

# ── pagination follows paging.next ───────────────────────────────────────────────────────
pages = [{"data": [{"id": 1}, {"id": 2}], "paging": {"next": "http://x/page2"}},
         {"data": [{"id": 3}]}]
cb._request = lambda url, **kw: pages.pop(0)
check("pagination follows next", [d["id"] for d in cb._get_all("edge")] == [1, 2, 3])

# ── strict model-output validation ───────────────────────────────────────────────────────
part = [{"platform": "p", "user": "u", "text": "t", "video": "v"} for _ in range(2)]
cb._llm = lambda *a, **k: json.dumps([
    {"i": 0, "class": "nonsense", "confidence": "high", "entities": "notalist"},
    {"i": 0, "class": "praise", "confidence": 0.9},          # duplicate index
    {"i": 99, "class": "praise", "confidence": 0.9},         # out of range
    {"i": 1, "class": "troll", "confidence": 7}])            # confidence out of bounds
res = cb._classify_once(part)
check("invalid class → other", res[0]["class"] == "other")
check("invalid confidence → 0.0", res[0]["confidence"] == 0.0)
check("invalid entities → []", res[0]["entities"] == [])
check("duplicate/out-of-range indices dropped", len(res) == 2)
check("confidence clamped to 1.0", res[1]["confidence"] == 1.0)

# ── atomic write leaves no tmp behind ────────────────────────────────────────────────────
with tempfile.TemporaryDirectory() as td:
    p = Path(td) / "f.json"
    cb._atomic_write(p, "hello")
    check("atomic write lands", p.read_text() == "hello")
    check("no tmp residue", not list(Path(td).glob("*.tmp")))

# ── garbage model output tolerance ───────────────────────────────────────────────────────
check("array sliced out of chatter",
      cb._slice_array('Sure! Here you go: [{"i":0}] hope that helps') == [{"i": 0}])
try:
    cb._slice_array("no json here")
    check("garbage raises cleanly", False)
except ValueError:
    check("garbage raises cleanly", True)

# ── platform dispatcher: the exact bug a 3rd platform used to hit ───────────────────────
# _publish()/post() used to inline `if platform.startswith("in"): IG else: FB` — with
# YouTube as a 3rd platform that silently misroutes to the Facebook endpoint. Pin the
# dispatcher's routing for every accepted spelling instead.
import youtube_comments  # noqa: E402
calls = []
cb._post_api = lambda path, **kw: calls.append(("meta", path)) or {}
youtube_comments.reply = lambda cid, text: calls.append(("youtube", cid)) or {}

for platform, expect in [("instagram", ("meta", "cX/replies")), ("in", ("meta", "cX/replies")),
                         ("facebook", ("meta", "cX/comments")), ("fa", ("meta", "cX/comments")),
                         ("youtube", ("youtube", "cX")), ("yo", ("youtube", "cX"))]:
    calls.clear()
    cb._reply_dispatch(platform, "cX", "reply text")
    check(f"dispatch({platform!r}) routes correctly", calls == [expect])

try:
    cb._reply_dispatch("tiktok", "cX", "reply text")
    check("unknown platform raises", False)
except ValueError:
    check("unknown platform raises", True)

with tempfile.TemporaryDirectory() as td:
    youtube_comments.ENV = Path(td) / "missing.env"
    check("fetch_yt() fails soft (returns []) when YOUTUBE_ENV is missing", cb.fetch_yt() == [])

print("----")
raise SystemExit(1 if fails else 0)
