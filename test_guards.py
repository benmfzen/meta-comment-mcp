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
    cb.post(dry=False)
    check("only the ✅ row posts (exactly 1 call)", calls == ["id_go/replies"])
    check("queue stamped ✅📤", "| ✅📤 |" in cb.QUEUE.read_text().splitlines()[10])
    calls.clear()
    cb.post(dry=False)
    check("idempotent: second run posts nothing", calls == [])

# ── garbage model output tolerance ───────────────────────────────────────────────────────
check("array sliced out of chatter",
      cb._slice_array('Sure! Here you go: [{"i":0}] hope that helps') == [{"i": 0}])
try:
    cb._slice_array("no json here")
    check("garbage raises cleanly", False)
except ValueError:
    check("garbage raises cleanly", True)

print("----")
raise SystemExit(1 if fails else 0)
