# meta-comment-mcp

**Human-in-the-loop comment automation for Instagram & Facebook — as a CLI and an MCP server.**

Built to run a real creator channel ([Da Big Red Button](https://linktr.ee/dabigredbutton), Warhammer 40k):
the pipeline pulls every unanswered comment from your recent reels, classifies it, drafts an on-brand
reply under 150 characters, and puts everything into a markdown review queue. Nothing is published
until a human flips a row to ✅ — then `post` publishes exactly what's in the queue, via the official
Meta Graph API. No scraping, no session cookies, no ToS gymnastics.

```
collect ──> classify (LLM batch) ──> review queue (markdown) ──> you approve ──> post
             praise / question             ⬜ → ✅ / ❌                     IG: /{id}/replies
             rules / troll / other                                      FB: /{id}/comments
```

## Why it's built this way

- **Queue-first.** Auto-posting replies you've never seen is how channels die. Every draft lands in
  a human-readable markdown table; you edit or approve rows in your editor. The cell content is
  exactly what gets posted.
- **Domain-safe by prompt contract.** Comments touching game rules or points get the `rules` class —
  drafts for those never contain invented numbers. Trolls get no draft at all.
- **Official API only.** Uses a long-lived Meta Page token with `instagram_manage_comments` /
  `pages_manage_engagement`. Calls are throttled (fresh Meta apps get velocity-flagged fast —
  ask me how I know).
- **Zero dependencies.** Python stdlib only. The LLM step shells out to the
  [Claude Code CLI](https://claude.com/claude-code) (`claude -p`) — swap `_llm()` for any model.

## Setup

1. **Meta app + token.** Create a Business-type app at [developers.facebook.com](https://developers.facebook.com),
   then generate a user token in the Graph API Explorer with:
   `pages_show_list, pages_read_engagement, pages_manage_engagement, read_insights, instagram_basic, instagram_manage_comments, business_management`.
   Exchange it for a long-lived token, then fetch your **page token** from `/me/accounts`
   (page tokens derived from long-lived user tokens don't expire).

2. **Environment.** Put this in `~/.config/meta/.env` (`chmod 600`):

   ```ini
   META_PAGE_TOKEN=EAAB...        # never-expiring page token
   META_PAGE_ID=1234567890        # your Facebook page ID
   META_IG_USER_ID=178414...      # your IG business account ID (via /{page-id}?fields=instagram_business_account)
   ```

   Optional: `COMMENT_QUEUE=/path/to/queue.md` · `COMMENT_PERSONA="You are the comment voice of ..."` ·
   `META_ENV=/path/to/.env` · `CLAUDE_BIN=/path/to/claude`

## CLI usage

```sh
python3 comment_bot.py collect         # pull + classify + write review queue
# ... open the queue, flip ⬜ to ✅ on rows you want published (edit drafts freely) ...
python3 comment_bot.py post --dry-run  # sanity check
python3 comment_bot.py post            # publish approved rows
```

## MCP server

`comment_mcp.py` exposes the pipeline to any MCP client (newline-delimited JSON-RPC over stdio,
hand-rolled, no SDK):

| Tool | What it does |
|---|---|
| `fetch_comments` | Raw unanswered comments from recent reels (fast, no LLM) |
| `collect_and_classify` | Full run: collect → classify → draft → (optionally) write the queue |
| `queue_status` | Queue counts: open / approved / published / skipped |

Register with Claude Code:

```sh
claude mcp add --scope user dbrb-comments -- python3 /path/to/comment_mcp.py
```

## Honest limitations

- **TikTok & YouTube are not included.** YouTube is a straightforward adapter via the YouTube Data
  API (`comments.insert`); TikTok comment management requires an audited TikTok Business API app.
  The queue format and classifier are platform-agnostic — adapters welcome.
- Replies only cover **top-level comments that have no reply yet**; threads are treated as handled.
- The classifier is one LLM batch call per 20 comments — cheap, but not deterministic. That's why
  the queue exists.

## License

MIT
