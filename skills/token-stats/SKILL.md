---
name: token-stats
description: Report Antigravity token consumption (uncached input, cache-read, output), cache hit rate, end-to-end latency and estimated TPS per model, day, conversation and model call, and generate an HTML dashboard. Use when the user asks how many tokens they used, about cache hits, latency, TTFT, TPS / generation speed, or wants a usage dashboard (token 消耗、缓存命中、延迟、TPS、用量统计).
---

# Antigravity token stats

Data source: local transcripts at
`~/.gemini/antigravity/brain/<conversation-id>/.system_generated/logs/transcript_full.jsonl`.
Each model call records `model`, `input_tokens` (uncached prompt),
`cache_read_tokens`, `output_tokens` and `created_at`.

## Interactive dashboard (preferred)

The plugin's MCP server `agy-token-stats_stats` provides the tool
`token_dashboard` (optional args `days`, `conversation`). Calling it renders the
live Token Stats dashboard (filters, refresh, 60 s auto-refresh) and returns a
text summary. Use it when the user wants to *see* their usage. The user can
also open it any time from the side pane "+" menu or the left sidebar entry
"Token Stats".

## Conversation names

The dashboard shows the user's current conversation names. Its MCP server
cannot reach Antigravity's conversation API, so names come from a cache file
(`~/.gemini/antigravity/plugin_data/agy-token-stats/titles.json`). The cache is
refreshed whenever `token_stats.py` runs from an agent shell, or explicitly with:

```
python ~/.gemini/config/plugins/agy-token-stats/skills/token-stats/scripts/sync_titles.py
```

When the user asks to sync conversation names (同步对话名称 — the dashboard's
"同步名称" button sends this request), run `sync_titles.py` and tell them to
press 刷新 in the dashboard.

## How to run the script

The script lives next to this file: `scripts/token_stats.py` (Python 3, stdlib only).
On this machine the full path is
`~/.gemini/config/plugins/agy-token-stats/skills/token-stats/scripts/token_stats.py`.

```
python <script> [--days N] [--conversation <id-prefix>] [--recent N] [--html <path>] [--json]
```

- Current conversation only: pass `--conversation <current conversation id>`.
- Time window: `--days 1`, `--days 7`, ...
- Always write the dashboard into the current conversation's artifact
  directory, e.g. `--html <artifact dir>/token_stats.html`, then give the user
  a clickable `file:///` link to it.
- Use `--json` if you need exact numbers for further analysis.

## Presenting results

Summarize the key numbers (total / input / cache read / output, cache hit
rate, latency p50/p90, TPS) and highlight anything notable (low cache hit
rate, a model that is much slower, a conversation that dominates usage).

Always state these caveats honestly:

- **TTFT is not recorded** in transcripts, so it cannot be reported.
- **Latency** is the end-to-end time of a model call with 1-second
  resolution, estimated from the start of the last tool step that call
  emitted. Final replies (no tool call) have no end timestamp and are
  excluded from latency / TPS.
- **TPS** = output tokens / latency. It includes TTFT and thinking tokens,
  so it underestimates pure decode speed and is noisy for short calls.
- Cache hit rate = cache_read / (input + cache_read).
