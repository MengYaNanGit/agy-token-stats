#!/usr/bin/env python3
"""Minimal stdio MCP server (stdlib only) exposing the token-stats dashboard as an MCP App.

Tools
  token_dashboard  - opens the dashboard (inline / side pane / sidebar entry points)
  app_get_stats    - app-only: returns fresh stats for the UI's refresh / filters
Resource
  ui://agy-token-stats/dashboard.html - the bundled single-file app
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "token-stats" / "scripts"))
import token_stats as ts  # noqa: E402

APP_URI = "ui://agy-token-stats/dashboard.html"
APP_HTML = Path(os.environ.get("AGY_TOKEN_STATS_APP_HTML") or ROOT / "ui" / "dist" / "app.html")
MAX_CALLS = 300  # keep tool results well under the 1 MiB limit
SERVER_INFO = {"name": "agy-token-stats", "version": "0.2.0"}

FILTER_SCHEMA = {
    "type": "object",
    "properties": {
        "days": {"type": "number", "description": "Only include model calls from the last N days. Omit for all time."},
        "conversation": {"type": "string", "description": "Conversation id (or prefix) to restrict to. Omit for all conversations."},
    },
    "additionalProperties": False,
}

TOOLS = [
    {
        "name": "token_dashboard",
        "title": "Token Stats",
        "description": (
            "Open the Antigravity token usage dashboard: uncached input / cache-read / output tokens, "
            "cache hit rate, end-to-end latency and estimated TPS per model, day, conversation and call. "
            "TTFT is not recorded and cannot be shown."
        ),
        "inputSchema": FILTER_SCHEMA,
        "_meta": {
            "ui": {"resourceUri": APP_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Token 用量统计"},
                    {"type": "global", "title": "Token 用量统计"},
                ]
            },
        },
    },
    {
        "name": "app_get_stats",
        "title": "Refresh token stats",
        "description": "Return token stats for the dashboard UI.",
        "inputSchema": FILTER_SCHEMA,
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "app_save_pricing",
        "title": "Save API pricing",
        "description": "Save custom model unit prices (USD per 1M tokens) and USD/CNY rate, then return updated stats.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "usd_to_cny": {"type": "number"},
                "models": {"type": "object"},
                "reset": {"type": "boolean"},
                "days": {"type": "number"},
                "conversation": {"type": "string"},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]


def compute(args: dict):
    args = args or {}
    days = args.get("days")
    conv = args.get("conversation") or None
    since = datetime.now(timezone.utc) - timedelta(days=float(days)) if days else None
    calls, convs = ts.load(ts.default_root(), conv, since)
    filters = {"days": days, "conversation": conv}
    if not calls:
        return None, filters
    report = ts.build_report(calls, convs)
    report["calls_total"] = len(report["calls"])
    report["calls"] = report["calls"][-MAX_CALLS:]
    report["filters"] = filters
    # Full conversation list (unfiltered by conversation) for the UI's selector.
    if conv:
        all_calls, all_convs = ts.load(ts.default_root(), None, since)
        report["conversation_options"] = _conv_options(ts.build_report(all_calls, all_convs)) if all_calls else []
    else:
        report["conversation_options"] = _conv_options(report)
    return report, filters


def _conv_options(report):
    return [{"id": cid, "title": a.get("title", ""), "last_active": a.get("last_active", ""),
             "total_tokens": a["total_tokens"]} for cid, a in report["by_conversation"].items()]


def summary_text(report):
    o = report["overall"]
    lines = [
        f"Model calls: {o['calls']}, total tokens {ts.fmt_n(o['total_tokens'])} "
        f"(input {ts.fmt_n(o['input_tokens'])}, cache read {ts.fmt_n(o['cache_read_tokens'])}, "
        f"output {ts.fmt_n(o['output_tokens'])}), cache hit rate {ts.fmt_pct(o['cache_hit_rate'])}.",
        f"Estimated API cost: {ts.fmt_usd(o.get('cost_usd'))} "
        f"(cache saved: {ts.fmt_usd(o.get('cache_saved_usd'))}).",
        f"Latency p50/p90 {ts.fmt_f(o['latency_p50_s'], 's')}/{ts.fmt_f(o['latency_p90_s'], 's')}, "
        f"TPS p50 {ts.fmt_f(o['tps_p50'])}, weighted {ts.fmt_f(o['tps_weighted'])}.",
        "By model:",
    ]
    for m, a in sorted(report["by_model"].items(), key=lambda kv: -kv[1]["total_tokens"]):
        lines.append(f"- {m}: {a['calls']} calls, {ts.fmt_n(a['total_tokens'])} tokens, "
                     f"est. {ts.fmt_usd(a.get('cost_usd'))}, "
                     f"cache hit {ts.fmt_pct(a['cache_hit_rate'])}, TPS p50 {ts.fmt_f(a['tps_p50'])}")
    lines.append("Top conversations:")
    top = sorted(report["by_conversation"].items(), key=lambda kv: -kv[1]["total_tokens"])[:5]
    for cid, a in top:
        lines.append(f"- {a.get('title') or cid[:8]} ({cid[:8]}): {ts.fmt_n(a['total_tokens'])} tokens, "
                     f"est. {ts.fmt_usd(a.get('cost_usd'))}, cache hit {ts.fmt_pct(a['cache_hit_rate'])}")
    lines.append("Note: TTFT is not recorded; latency/TPS are end-to-end estimates (1 s resolution).")
    return "\n".join(lines)


def call_tool(name, args):
    if name == "app_save_pricing":
        args = args or {}
        ts.save_pricing_config(
            usd_to_cny=args.get("usd_to_cny"),
            models=args.get("models"),
            reset=bool(args.get("reset")),
        )
        name = "app_get_stats"
    if name not in ("token_dashboard", "app_get_stats"):
        raise KeyError(name)
    report, filters = compute(args)
    if report is None:
        return {"content": [{"type": "text", "text": "No model calls found for these filters."}],
                "structuredContent": {"empty": True, "filters": filters}}
    text = summary_text(report) if name == "token_dashboard" else "ok"
    return {"content": [{"type": "text", "text": text}], "structuredContent": report}


def read_app_html():
    if APP_HTML.is_file():
        return APP_HTML.read_text(encoding="utf-8")
    return ("<!doctype html><meta charset=utf-8><body style='font-family:sans-serif'>"
            f"Dashboard UI not built. Run <code>npm install &amp;&amp; npm run build</code> in {ROOT / 'ui'}.</body>")


def handle(msg):
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion") or "2025-06-18",
            "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        try:
            return call_tool(params.get("name"), params.get("arguments") or {})
        except KeyError:
            raise RpcError(-32602, f"unknown tool: {params.get('name')}")
        except Exception as exc:  # report tool failures as tool errors
            traceback.print_exc(file=sys.stderr)
            return {"content": [{"type": "text", "text": f"error: {exc}"}], "isError": True}
    if method == "resources/list":
        return {"resources": [{
            "uri": APP_URI, "name": "Token Stats dashboard",
            "mimeType": "text/html;profile=mcp-app",
            "_meta": {"ui": {"prefersBorder": False}},
        }]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        if params.get("uri") != APP_URI:
            raise RpcError(-32002, f"resource not found: {params.get('uri')}")
        return {"contents": [{
            "uri": APP_URI, "mimeType": "text/html;profile=mcp-app", "text": read_app_html(),
            "_meta": {"ui": {"prefersBorder": False}},
        }]}
    if method == "prompts/list":
        return {"prompts": []}
    raise RpcError(-32601, f"method not found: {method}")


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def send(obj):
    data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def main():
    for raw in sys.stdin.buffer:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        if "id" not in msg or msg.get("method") is None:
            continue  # notification or response: nothing to do
        try:
            send({"jsonrpc": "2.0", "id": msg["id"], "result": handle(msg)})
        except RpcError as e:
            send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": e.code, "message": e.message}})
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32603, "message": str(e)}})


if __name__ == "__main__":
    main()
