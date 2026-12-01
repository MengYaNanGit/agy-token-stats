# agy-token-stats

English | [简体中文](README.zh-CN.md)

A token usage, prompt cache, API cost, and latency analytics plugin for **Google Antigravity** (MCP App + Skill + CLI).

Reads local conversation transcripts (`~/.gemini/antigravity/brain/<conversation-id>/.system_generated/logs/transcript_full.jsonl`) to analyze uncached input tokens, cache-read tokens, output tokens, cache hit rate, estimated API cost, end-to-end latency, and TPS — with an interactive dashboard built right into Antigravity.

## Features

- **Interactive Dashboard (MCP App)**: Open full-page from the left sidebar or alongside your chat from the right-hand auxiliary pane (`+` menu). Automatically follows Antigravity light/dark host themes with optional 60-second auto-refresh.
- **Daily Breakdown & Per-Model Drill-Down**: Stacked daily bar chart (cache read / uncached input / output). Click any day's bar to inspect exact token counts, estimated cost, and a **per-model breakdown for that day** (unused models are excluded automatically).
- **API Cost Estimation**: Built-in public reference pricing for common Gemini and Claude models, instant `USD ($)` / `CNY (¥)` toggle, cache savings estimate, and an in-app pricing editor (`单价`) that persists custom unit rates and exchange rate locally.
- **Multi-Dimensional Views**: Filter by time window (All / 24h / 7d / 30d) or conversation, and switch across **Models**, **Conversations**, and **Recent Calls** tabs.
- **Zero Third-Party Python Dependencies**: Both the MCP server and CLI script use Python 3 stdlib only. A pre-built single-file `ui/dist/app.html` is committed so it works out of the box without Node.js.

## Installation

Clone this repository into your global Antigravity plugins directory:

```bash
git clone https://github.com/MengYaNanGit/agy-token-stats.git ~/.gemini/config/plugins/agy-token-stats
```

Windows PowerShell:

```powershell
git clone https://github.com/MengYaNanGit/agy-token-stats.git "$env:USERPROFILE\.gemini\config\plugins\agy-token-stats"
```

> **Note**: `mcp_config.json` invokes `python` by default. If your system uses `python3` (common on macOS/Linux) or if `python` on Windows resolves to the Microsoft Store stub, update `"command"` in `mcp_config.json` to your local Python executable path.

Antigravity discovers the plugin automatically without a restart (if the server doesn't appear immediately, refresh `agy-token-stats_stats` under **Customizations → MCP Servers**).

## Usage

- **Left Sidebar (Full Page)**: Click `Plugins → Token 用量统计`.
- **Right Auxiliary Pane**: Click the split-pane icon at the top right → `+` → `Token 用量统计`.
- **In Chat**: Ask things like *"Show my token usage and estimated cost for the last 7 days"* or *"Compare latency and TPS across models"*.
- **Syncing Renamed Conversation Titles**: Because Antigravity isolates MCP server processes from `ConversationService`, renamed titles are cached separately. After renaming conversations, click **同步名称** in the Conversations tab (when opened in the side pane) or ask the agent in any chat to *"sync conversation titles"*.

### CLI Usage

```bash
python skills/token-stats/scripts/token_stats.py                 # All conversations
python skills/token-stats/scripts/token_stats.py --days 7        # Last 7 days
python skills/token-stats/scripts/token_stats.py -c <conv-id>    # Filter by conversation ID prefix
python skills/token-stats/scripts/token_stats.py --html out.html # Export standalone HTML report
python skills/token-stats/scripts/token_stats.py --json          # Output raw JSON
```

## Metric Definitions & Caveats

- **Input / Cache Read / Output**: Directly summed from `input_tokens` (uncached prompt), `cache_read_tokens`, and `output_tokens` (includes thinking/reasoning tokens) in local transcripts.
- **Cache Hit Rate**: `cache_read / (input + cache_read)`.
- **Estimated API Cost**: Calculated from standard public per-1M-token rates (uncached input / cache read / output). Cache-write surcharges and long-context (`>200K`) pricing tiers are not separately recorded in transcripts. Rates and FX can be customized in the dashboard.
- **TTFT / Latency / TPS**: Time-to-first-token (TTFT) is not recorded in transcripts. Latency is an end-to-end estimate (1-second resolution) measured from the start of a model call to the start of the last tool step it emitted; final text-only replies have no end timestamp and are excluded from latency/TPS. `TPS = output_tokens / latency`, which includes TTFT and thinking time and therefore underestimates pure decode speed.

## Developing the UI

```bash
cd ui
npm install
npm run build   # Bundles src/app.ts + src/index.html -> dist/app.html
```

Reopen the dashboard view in Antigravity to load the updated `ui/dist/app.html`.
