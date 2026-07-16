# meta-comment-mcp

**Grounded, human-in-the-loop comment automation for Instagram & Facebook — as a CLI and an MCP server.**

Point it at three things — your **Meta token**, your **grounding source**, your **language** — and it
pulls every unanswered comment from your recent reels, classifies it, drafts an on-brand reply that is
*provably* backed by your facts, and puts everything into a markdown review queue. Nothing is published
until a human flips a row to ✅. Built to run a real creator channel
([Da Big Red Button](https://linktr.ee/dabigredbutton), Warhammer 40k).

```
collect ─> classify ─> ground (YOUR facts) ─> draft ─> deterministic guards ─> review queue ─> post
                                                        · quotes must be verbatim     ⬜ → ✅/❌
follow-ups on our replies ─> verdict ─> lessons ledger  · numbers must be in facts
        (the closed loop)      └─> injected into every   · domain terms must be backed
                                   future prompt         · variance vs. recent replies
```

## The guard stack (deterministic, not prompt-hope)

- **Quote mandate.** Anything inside quotation marks in a reply must appear **verbatim** in the
  grounding source. Paraphrase is how factual drift happens; quotes are how it's caught.
- **Number guard.** Every number in a reply must literally occur in the facts block — otherwise the
  reply is rewritten without numbers.
- **Keyword guard.** Domain terms (`DOMAIN_KEYWORDS`) used in a reply must be backed by the facts.
- **Error-ownership policy.** If a commenter rightly corrects you, the reply owns the mistake and
  corrects the record — it never deflects.
- **The closed loop.** Replies to your replies are re-ingested with full thread context and judged
  (`user_correct | we_correct | neutral`). When the user was right, a one-line lesson lands in
  `LESSONS_FILE` — and the last five lessons are injected into every future reply prompt.
- **Variance.** A rolling memory of recent replies plus a similarity check keeps replies from ever
  looking copy-pasted.

All of this is enforced in ~40 lines of plain Python (`guard_check`) with a revise-then-fallback
chain: fail a guard → one targeted rewrite → still failing → claim-free reply. See `test_guards.py`.

## Setup

1. **Meta app + token** (one-time): create a Business-type app on
   [developers.facebook.com](https://developers.facebook.com), generate a user token in the Graph API
   Explorer with `pages_show_list, pages_read_engagement, pages_manage_engagement, read_insights,
   instagram_basic, instagram_manage_comments, business_management`, exchange it for a long-lived
   token, then fetch your **page token** from `/me/accounts` (page tokens don't expire).

2. **`~/.config/meta/.env`** (`chmod 600`):

   ```ini
   META_PAGE_TOKEN=EAAB...
   META_PAGE_ID=1234567890
   META_IG_USER_ID=178414...
   ```

3. **Grounding** — pick one:
   - `GROUNDING_CMD="/path/to/my_facts.sh"` — any executable. Receives
     `{"entities": [...], "comment": "...", "context": "..."}` on stdin, prints a facts block.
     This is your single source of truth: whatever it prints is what replies may quote.
   - `FACTS_DIR=/path/to/knowledge` — a folder of markdown files; a naive keyword retriever picks
     the most relevant paragraphs. Good enough to start, no code required.

4. **Voice & language** (optional):

   ```ini
   REPLY_LANGUAGE=English          # or German, Spanish, ...
   COMMENT_PERSONA="You are the comment voice of ..."
   REPLY_MAX_CHARS=150
   DOMAIN_KEYWORDS=ASSAULT,AURA,FEEL NO PAIN   # terms that trigger the keyword guard
   ```

The LLM step shells out to the [Claude Code CLI](https://claude.com/claude-code) (`claude -p`) —
swap `_llm()` for any model.

## CLI usage

```sh
python3 comment_bot.py collect         # pull + classify + ground + write review queue
# ... open the queue, flip ⬜ to ✅ on rows you want published (edit drafts freely) ...
python3 comment_bot.py post --dry-run  # sanity check
python3 comment_bot.py post            # publish approved rows
```

## MCP server

`comment_mcp.py` exposes the pipeline to any MCP client (newline-delimited JSON-RPC over stdio,
hand-rolled, zero dependencies):

| Tool | What it does |
|---|---|
| `fetch_comments` | Raw unanswered comments from recent reels (fast, no LLM) |
| `collect_and_classify` | Full guarded run: collect → classify → ground → draft → queue |
| `queue_status` | Queue counts: open / approved / published / skipped |
| `post_approved` | Publish exactly the human-approved (✅) rows — `dry_run` defaults to true |

Register with Claude Code:

```sh
claude mcp add --scope user my-comments -- python3 /path/to/comment_mcp.py
```

## Honest limitations

- **TikTok & YouTube adapters are not included.** YouTube is straightforward via the YouTube Data
  API; TikTok comment management needs an audited TikTok Business API app. The classifier, guards,
  queue and loop are platform-agnostic — adapters welcome.
- The number/quote guards check *presence in the source*, not semantics. They catch drift and
  invention reliably; they don't replace having a good grounding source.
- Fresh Meta apps get velocity-flagged fast — calls are throttled (`THROTTLE_S`), keep it that way.

## License

MIT
