# claude-thermostat

Hooks that watch Claude Code session cost and produce a post-session cooldown report.

## Key files

- `claude-thermostat.sh` — in-session cost-threshold alert, invoked by the `Stop` event
- `cooldown-report.sh` — post-session cost-reduction post-mortem, invoked by the `SessionEnd` event; writes to `~/.claude/thermostat/reports/<session_id>.md` and appends a line to `~/.claude/thermostat/reports.log`
- `print-latest-cooldown.sh` — pretty-prints a cooldown report to the terminal (intended for use from a `claude` shell wrapper after the process exits)
- `context-audit.sh` — static audit of the always-on config surface (CLAUDE.md, rules, skill/agent descriptions, configured-vs-used MCP servers); transcript-independent
- `idle-notify.sh` — optional `Notification`-hook desktop alert when Claude is blocked on input
- `_lib.py` — shared pricing table, dedup helpers, session-filter helpers
- State files: `~/.claude/thermostat/<session_id>.json`
- Optional config: `~/.claude/thermostat/config.env` (sourced at the top of the thermostat hook; overrides env vars)

## How the thermostat works

1. Reads `session_id`, `transcript_path`, `stop_hook_active` from stdin JSON
2. Skips immediately if `stop_hook_active` is true (prevents loop after the previous fire re-activates Claude)
3. Incrementally parses the transcript JSONL — the state file's `tx` block persists a byte offset, running per-model token totals, and a rolling 30-call tool window, so each Stop only reads the lines appended since the last one (a shrunken file triggers a full re-scan). Cost, antipattern detection, and state save all happen in one python process; a nag adds one more.
4. Checks four signals: session age, turn count, cost, and last-turn context size
5. If a setpoint is crossed AND the cooldown (turns since last fire) has elapsed: prints the alert to stderr, exits 2
6. Exit 2 from a Stop hook re-activates Claude, which relays the alert to the user

## Setpoints

All configurable via env vars (see README). Cost is the only enabled trigger by default ($50). Time, turn count, and context size all default to `0` (disabled) — they still get computed and displayed in the header, but don't fire on their own. Antipattern detection is on by default and fires regardless of cost.

## Background-task awareness

`_lib.bg_update` / `bg_live` track live background tasks inside the incremental parse; the set persists in `tx.bg` as `{task_id: launch_unix}` (a full re-scan rebuilds it). Launch markers: user row `toolUseResult` with `status: async_launched` + `agentId`, `resumedAgentId` (SendMessage resume), `backgroundTaskId` (Bash), and tool_result text `Workflow launched in background. Task ID: <id>`. Completion: a `<task-notification>` with `<task-id>` and any non-running `<status>`, found in `queue-operation`, `attachment` (queued_command) or user rows; duplicates are harmless because removal is idempotent. Subagent `SubagentHandback` lives in the child's own transcript, so it is not used. Expiry: `CLAUDE_THERMOSTAT_BG_TTL_MIN` (default 360, `0` disables). When N > 0 the nag (see `claude-thermostat.sh`, output line 17 `bg_n`) omits `/clear`, adds a warning and a directive, and annotates `/compact`. Tests: `tests/test_bg.py`, run from `check.sh`.

## Auto-delegation

When `CLAUDE_THERMOSTAT_AUTODELEGATE_K` is set to a non-zero value, the nag message includes a directive instructing Claude to automatically route the next exploration task to a subagent when context exceeds the threshold — rather than just offering delegation as an option. `CLAUDE_THERMOSTAT_SUBAGENT_MODEL` appends a model hint to that directive (e.g. `claude-haiku-4-5-20251001` for cheaper exploration subagents).

## Pricing map

Lives in `_lib.py` as `PRICING` (a `{model_id: (input, cache_write, cache_read, output)}` map in per-million-token dollars). `lookup_pricing()` strips trailing `-YYYYMMDD` suffixes and `[...]` context-tier suffixes before matching, so dated transcript IDs (e.g. `claude-haiku-4-5-20251001`) and tiered IDs (e.g. `claude-fable-5[1m]`) still resolve. Sonnet 5 introductory pricing ($2/$10 through 2026-08-31) is applied date-aware and flips to standard rates automatically. Update when Anthropic changes pricing or adds new models, and verify against https://www.anthropic.com/pricing.

## Billing correctness

Claude Code's transcript re-appends the same assistant message (same `message.id`) on every tool round-trip. `_lib.dedupe_turn` collapses by `message.id` before billing, so input/cache-write/output are each counted once per real API call. Cache_read is billed on every unique call (Anthropic charges cache-read per request that hits cache).

## Cooldown (deadband)

Measured in turns (`last_nag_turn` vs current `turn_count`), not seconds. An idle session doesn't re-fire on first resumption — it takes `COOLDOWN_TURNS` of actual work.
