#!/usr/bin/env python3
"""Antigravity token / cache / latency statistics.

Reads local conversation transcripts at
  ~/.gemini/antigravity/brain/<conversation-id>/.system_generated/logs/transcript_full.jsonl
and reports, per model / day / conversation / call:
  - uncached input tokens, cache-read tokens, output tokens
  - cache hit rate = cache_read / (input + cache_read)
  - end-to-end latency of a model call (estimated from step timestamps)
  - estimated TPS = output_tokens / latency  (includes TTFT, so it is a lower bound)

Limitations: transcripts do not record time-to-first-token (TTFT), and timestamps
have 1-second resolution. Latency can only be estimated for model calls that are
directly followed by another agent step (e.g. a tool call); the final reply of a
turn has no end timestamp and is excluded from latency/TPS.

Usage:
  python token_stats.py                      # text summary of all conversations
  python token_stats.py --days 7             # last 7 days only
  python token_stats.py --conversation d558  # one conversation (id prefix)
  python token_stats.py --html out.html      # also write an HTML dashboard
  python token_stats.py --json               # machine-readable output
"""
from __future__ import annotations

import argparse
import html
import json
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAX_GAP_SECONDS = 600  # gaps longer than this are treated as idle time, not latency


# ----------------------------------------------------------------------------
# Loading
# ----------------------------------------------------------------------------

def parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def request_snippet(content, limit=60):
    if not content:
        return ""
    text = str(content)
    start = text.find("<USER_REQUEST>")
    if start >= 0:
        end = text.find("</USER_REQUEST>", start)
        text = text[start + len("<USER_REQUEST>"): end if end >= 0 else None]
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def default_root():
    env = os.environ.get("AGY_BRAIN_DIR")
    if env:
        return Path(env)
    return Path.home() / ".gemini" / "antigravity" / "brain"


# ----------------------------------------------------------------------------
# Conversation titles (Antigravity ConversationService, documented HTTP+JSON API)
# ----------------------------------------------------------------------------

_TITLE_CACHE = {"at": 0.0, "titles": {}}
TITLE_CACHE_SECONDS = 20


def _conv_rpc(method, body, timeout=3):
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS")
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
    if not addr or not token:
        return None
    import urllib.request
    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/{method}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connect-Protocol-Version": "1",
                 "x-antigravity-csrf-token": token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _title_of(conv):
    return ((conv.get("annotations") or {}).get("title")
            or (conv.get("state") or {}).get("summary") or "").strip()


def _title_cache_file():
    base = os.environ.get("PLUGIN_DATA") or str(
        Path.home() / ".gemini" / "antigravity" / "plugin_data" / "agy-token-stats")
    return Path(base) / "titles.json"


def _read_title_file():
    try:
        data = json.loads(_title_cache_file().read_text(encoding="utf-8"))
        return data.get("titles") or {}
    except Exception:
        return {}


def _write_title_file(titles):
    try:
        f = _title_cache_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps({"updated_at": datetime.now(timezone.utc).isoformat(),
                                   "titles": titles}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)
    except Exception:
        pass


def has_conversation_api():
    return bool(os.environ.get("ANTIGRAVITY_LS_ADDRESS") and os.environ.get("ANTIGRAVITY_CSRF_TOKEN"))


def title_file_age_seconds():
    try:
        import time
        return time.time() - _title_cache_file().stat().st_mtime
    except OSError:
        return None


def fetch_titles(ids=(), use_memory_cache=True):
    """Return {conversation_id: title} using the user's current conversation names.

    Uses Antigravity's ConversationService when this process has access to it
    (agent shells, hooks) and saves the result to a small cache file; processes
    without access (e.g. the MCP server) read that cache file instead.
    """
    import time
    if not has_conversation_api():
        return {k: v for k, v in _read_title_file().items() if v}
    now = time.time()
    fresh = use_memory_cache and now - _TITLE_CACHE["at"] < TITLE_CACHE_SECONDS
    titles = dict(_TITLE_CACHE["titles"]) if fresh else {}
    try:
        if not titles:
            token = None
            for _ in range(20):  # up to 2000 conversations
                body = {"pageSize": 100, "includeArchived": True}
                if token:
                    body["pageToken"] = token
                res = _conv_rpc("ListConversations", body)
                if res is None:
                    return {k: v for k, v in _read_title_file().items() if v}
                for c in res.get("conversations") or []:
                    t = _title_of(c)
                    if t:
                        titles[c["id"]] = t
                token = res.get("nextPageToken")
                if not token:
                    break
        # Child / subagent conversations are not listed by default; look them up.
        missing = [i for i in ids if i not in titles][:50]
        for cid in missing:
            try:
                res = _conv_rpc("GetConversation", {"conversationId": cid}) or {}
                c = res.get("conversation") or res
                titles[cid] = _title_of(c)  # cache misses too ("" -> transcript fallback)
            except Exception:
                titles[cid] = ""
    except Exception:
        return {k: v for k, v in (titles or _read_title_file()).items() if v}
    _TITLE_CACHE.update(at=now, titles=titles)
    _write_title_file({k: v for k, v in titles.items() if v})
    return {k: v for k, v in titles.items() if v}


def load(root: Path, conv_prefix=None, since=None):
    calls, convs = [], {}
    for path in sorted(root.glob("*/.system_generated/logs/transcript_full.jsonl")):
        cid = path.parents[2].name
        if conv_prefix and not cid.startswith(conv_prefix):
            continue
        steps = []
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    steps.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        steps.sort(key=lambda s: s.get("step_index", 0))

        title = ""
        for s in steps:
            if s.get("type") == "USER_INPUT":
                title = request_snippet(s.get("content", ""))
                break

        conv_calls = []
        for i, s in enumerate(steps):
            if s.get("source") != "MODEL" or "output_tokens" not in s:
                continue
            ts = parse_ts(s.get("created_at"))
            if since and ts and ts < since:
                continue
            latency = None
            if ts:
                # The tool steps emitted by this response start as soon as each
                # tool call has been streamed, so the start time of the LAST tool
                # step approximates the end of the response. Only agent-owned
                # steps count; user/system messages mean idle time.
                end = None
                j = i + 1
                while j < len(steps) and steps[j].get("source") == "MODEL" \
                        and "output_tokens" not in steps[j]:
                    t = parse_ts(steps[j].get("created_at"))
                    if t and (end is None or t > end):
                        end = t
                    j += 1
                if end:
                    gap = (end - ts).total_seconds()
                    if 0 < gap <= MAX_GAP_SECONDS:
                        latency = gap
            inp = int(s.get("input_tokens") or 0)
            cache = int(s.get("cache_read_tokens") or 0)
            out = int(s.get("output_tokens") or 0)
            conv_calls.append({
                "conversation": cid,
                "step": s.get("step_index"),
                "model": s.get("model") or "unknown",
                "time": ts.isoformat() if ts else None,
                "_ts": ts,
                "input_tokens": inp,
                "cache_read_tokens": cache,
                "output_tokens": out,
                "prompt_tokens": inp + cache,
                "latency_s": latency,
                "tps": round(out / latency, 1) if latency else None,
                "tool_call": bool(s.get("tool_calls")),
                "thinking": bool(s.get("thinking")),
            })
        if conv_calls:
            convs[cid] = {"id": cid, "title": title}
            calls.extend(conv_calls)
    live = fetch_titles(list(convs))
    for cid, c in convs.items():
        if live.get(cid):
            c["title"] = live[cid]
    calls.sort(key=lambda c: c["_ts"] or datetime.min.replace(tzinfo=timezone.utc))
    return calls, convs


# ----------------------------------------------------------------------------
# API Pricing (USD per 1M tokens)
# ----------------------------------------------------------------------------

DEFAULT_USD_TO_CNY = 7.25

# Prefix-matched against lowercase model names (longest match wins).
# Values are standard public API rates in USD per 1M tokens:
#   input      = uncached input tokens
#   cache_read = prompt cache read tokens
#   output     = output tokens (incl. thinking/reasoning tokens)
DEFAULT_PRICING = {
    # Claude 5.5
    "claude-opus-5-5": {"input": 4.00, "cache_read": 0.20, "output": 20.00},
    "claude-sonnet-5-5": {"input": 2.00, "cache_read": 0.10, "output": 10.00},
    # Claude 4.x fallback
    "claude-opus-4-6": {"input": 5.00, "cache_read": 0.50, "output": 25.00},
    "claude-opus-4-5": {"input": 5.00, "cache_read": 0.50, "output": 25.00},
    "claude-opus-4": {"input": 15.00, "cache_read": 1.50, "output": 75.00},
    "claude-sonnet-4": {"input": 3.00, "cache_read": 0.30, "output": 15.00},
    "claude-haiku-4": {"input": 1.00, "cache_read": 0.10, "output": 5.00},
    # Gemini 4
    "gemini-4-carbon": {"input": 4.00, "cache_read": 0.20, "output": 20.00},
    "gemini-4-argon": {"input": 4.00, "cache_read": 0.20, "output": 20.00},
    "gemini-4-neon": {"input": 3.00, "cache_read": 0.15, "output": 15.00},
    "gemini-4-hydrogen": {"input": 1.50, "cache_read": 0.075, "output": 7.50},
    # Gemini 3.x / 2.5
    "gemini-3.8-flash": {"input": 0.75, "cache_read": 0.075, "output": 3.75},
    "gemini-3.5-flash-lite": {"input": 0.30, "cache_read": 0.03, "output": 2.50},
    "gemini-3.1-pro": {"input": 2.00, "cache_read": 0.20, "output": 12.00},
    "gemini-3-pro": {"input": 2.00, "cache_read": 0.20, "output": 12.00},
    "gemini-3-flash": {"input": 0.50, "cache_read": 0.05, "output": 3.00},
    "gemini-2.5-pro": {"input": 1.25, "cache_read": 0.125, "output": 10.00},
    "gemini-2.5-flash-lite": {"input": 0.10, "cache_read": 0.01, "output": 0.40},
    "gemini-2.5-flash": {"input": 0.30, "cache_read": 0.03, "output": 2.50},
}


def _pricing_file():
    base = os.environ.get("PLUGIN_DATA") or str(
        Path.home() / ".gemini" / "antigravity" / "plugin_data" / "agy-token-stats")
    return Path(base) / "pricing.json"


def load_pricing_config():
    cfg = {"usd_to_cny": DEFAULT_USD_TO_CNY, "models": {}}
    try:
        raw = json.loads(_pricing_file().read_text(encoding="utf-8"))
        if isinstance(raw.get("usd_to_cny"), (int, float)) and raw["usd_to_cny"] > 0:
            cfg["usd_to_cny"] = float(raw["usd_to_cny"])
        if isinstance(raw.get("models"), dict):
            for k, v in raw["models"].items():
                if isinstance(v, dict) and all(isinstance(v.get(f), (int, float)) and v[f] >= 0
                                               for f in ("input", "cache_read", "output")):
                    cfg["models"][str(k)] = {
                        "input": float(v["input"]),
                        "cache_read": float(v["cache_read"]),
                        "output": float(v["output"]),
                    }
    except Exception:
        pass
    return cfg


def save_pricing_config(usd_to_cny=None, models=None, reset=False):
    f = _pricing_file()
    if reset:
        try:
            f.unlink()
        except FileNotFoundError:
            pass
        return load_pricing_config()
    cur = load_pricing_config()
    if isinstance(usd_to_cny, (int, float)) and usd_to_cny > 0:
        cur["usd_to_cny"] = float(usd_to_cny)
    if isinstance(models, dict):
        cleaned = {}
        for k, v in models.items():
            if v is None:
                continue
            if isinstance(v, dict) and all(isinstance(v.get(field), (int, float)) and v[field] >= 0
                                           for field in ("input", "cache_read", "output")):
                cleaned[str(k)] = {
                    "input": float(v["input"]),
                    "cache_read": float(v["cache_read"]),
                    "output": float(v["output"]),
                }
        cur["models"] = cleaned
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, f)
    return cur


def _match_price(model: str, table: dict):
    low = (model or "").lower()
    if model in table:
        return table[model]
    if low in table:
        return table[low]
    best = None
    for prefix, price in table.items():
        if low.startswith(prefix.lower()):
            if best is None or len(prefix) > len(best[0]):
                best = (prefix, price)
    return best[1] if best else None


def resolve_price(model: str, custom_models: dict | None = None):
    if custom_models:
        p = _match_price(model, custom_models)
        if p is not None:
            return {**p, "custom": True}
    p = _match_price(model, DEFAULT_PRICING)
    if p is not None:
        return {**p, "custom": False}
    return None


def _apply_costs(calls, pricing_cfg):
    custom = pricing_cfg.get("models") or {}
    for c in calls:
        p = resolve_price(c["model"], custom)
        if p is None:
            c["cost_usd"] = None
            c["cost_input_usd"] = None
            c["cost_cache_usd"] = None
            c["cost_output_usd"] = None
            c["cache_saved_usd"] = None
        else:
            ci = c["input_tokens"] * p["input"] / 1e6
            cc = c["cache_read_tokens"] * p["cache_read"] / 1e6
            co = c["output_tokens"] * p["output"] / 1e6
            saved = c["cache_read_tokens"] * max(0.0, p["input"] - p["cache_read"]) / 1e6
            c["cost_input_usd"] = round(ci, 6)
            c["cost_cache_usd"] = round(cc, 6)
            c["cost_output_usd"] = round(co, 6)
            c["cost_usd"] = round(ci + cc + co, 6)
            c["cache_saved_usd"] = round(saved, 6)


# ----------------------------------------------------------------------------
# Aggregation
# ----------------------------------------------------------------------------

def pct(values, q):
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def aggregate(items):
    inp = sum(c["input_tokens"] for c in items)
    cache = sum(c["cache_read_tokens"] for c in items)
    out = sum(c["output_tokens"] for c in items)
    timed = [c for c in items if c["latency_s"]]
    lat = [c["latency_s"] for c in timed]
    tps = [c["tps"] for c in timed if c["tps"] is not None]
    timed_out = sum(c["output_tokens"] for c in timed)
    timed_dur = sum(lat)
    priced = [c for c in items if c.get("cost_usd") is not None]
    cost_in = sum(c["cost_input_usd"] for c in priced)
    cost_ca = sum(c["cost_cache_usd"] for c in priced)
    cost_out = sum(c["cost_output_usd"] for c in priced)
    cost_tot = cost_in + cost_ca + cost_out
    saved = sum(c["cache_saved_usd"] for c in priced)
    return {
        "calls": len(items),
        "input_tokens": inp,
        "cache_read_tokens": cache,
        "output_tokens": out,
        "total_tokens": inp + cache + out,
        "cache_hit_rate": (cache / (inp + cache)) if (inp + cache) else None,
        "timed_calls": len(timed),
        "latency_p50_s": pct(lat, 0.5),
        "latency_p90_s": pct(lat, 0.9),
        "tps_p50": pct(tps, 0.5),
        "tps_weighted": (timed_out / timed_dur) if timed_dur else None,
        "cost_usd": round(cost_tot, 6) if priced else None,
        "cost_input_usd": round(cost_in, 6) if priced else None,
        "cost_cache_usd": round(cost_ca, 6) if priced else None,
        "cost_output_usd": round(cost_out, 6) if priced else None,
        "cache_saved_usd": round(saved, 6) if priced else None,
        "unpriced_calls": len(items) - len(priced),
    }


def group(calls, keyfn):
    buckets = defaultdict(list)
    for c in calls:
        buckets[keyfn(c)].append(c)
    return {k: aggregate(v) for k, v in buckets.items()}


def local_day(c):
    ts = c["_ts"]
    return ts.astimezone().strftime("%Y-%m-%d") if ts else "unknown"


def build_report(calls, convs):
    pricing_cfg = load_pricing_config()
    _apply_costs(calls, pricing_cfg)
    by_conv = group(calls, lambda c: c["conversation"])
    for cid, agg in by_conv.items():
        agg["title"] = convs.get(cid, {}).get("title", "")
        times = [c["_ts"] for c in calls if c["conversation"] == cid and c["_ts"]]
        agg["last_active"] = max(times).astimezone().strftime("%Y-%m-%d %H:%M") if times else ""
    day_buckets = defaultdict(list)
    for c in calls:
        day_buckets[local_day(c)].append(c)
    by_day = {}
    for day in sorted(day_buckets):
        dc = day_buckets[day]
        agg = aggregate(dc)
        per_model = group(dc, lambda c: c["model"])
        agg["by_model"] = dict(
            sorted(
                ((m, a) for m, a in per_model.items() if a["calls"] > 0 and a["total_tokens"] > 0),
                key=lambda kv: -kv[1]["total_tokens"],
            )
        )
        by_day[day] = agg
    by_model = group(calls, lambda c: c["model"])
    seen_models = sorted(by_model.keys(), key=lambda m: -by_model[m]["total_tokens"])
    custom_models = pricing_cfg.get("models") or {}
    pricing_meta = {
        "usd_to_cny": pricing_cfg["usd_to_cny"],
        "models": {m: resolve_price(m, custom_models) for m in seen_models},
        "defaults": {m: resolve_price(m, None) for m in seen_models},
    }
    age = title_file_age_seconds()
    synced = (datetime.now().astimezone() - timedelta(seconds=age)).isoformat(timespec="seconds") \
        if age is not None else None
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "titles_synced_at": synced,
        "pricing": pricing_meta,
        "overall": aggregate(calls),
        "by_model": by_model,
        "by_day": by_day,
        "by_conversation": dict(sorted(by_conv.items(), key=lambda kv: kv[1]["last_active"], reverse=True)),
        "calls": [{k: v for k, v in c.items() if not k.startswith("_")} for c in calls],
        "notes": [
            "input_tokens = uncached prompt tokens; cache_read_tokens = prompt tokens served from cache.",
            "cache_hit_rate = cache_read / (input + cache_read).",
            "TTFT is not recorded in transcripts. latency = end-to-end time of a model call "
            "(1-second resolution), estimated from the start of the last tool step it emitted; "
            "final replies (no tool call) have no end timestamp and are excluded.",
            "TPS = output_tokens / latency, which includes TTFT, so it underestimates pure decode speed.",
        ],
    }


# ----------------------------------------------------------------------------
# Text output
# ----------------------------------------------------------------------------

def fmt_n(n):
    if n is None:
        return "-"
    n = float(n)
    for unit, div in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(n) >= div:
            return f"{n / div:.2f}{unit}"
    return f"{n:.0f}"


def fmt_pct(x):
    return "-" if x is None else f"{x * 100:.1f}%"


def fmt_f(x, unit=""):
    return "-" if x is None else f"{x:.1f}{unit}"


def fmt_usd(x):
    if x is None:
        return "-"
    if x == 0:
        return "$0.00"
    if x < 0.01:
        return f"${x:.4f}"
    return f"${x:.2f}"


def table(headers, rows):
    widths = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h))
              for i, h in enumerate(headers)]
    line = "  ".join(str(h).ljust(w) for h, w in zip(headers, widths))
    out = [line, "  ".join("-" * w for w in widths)]
    for r in rows:
        out.append("  ".join(str(v).ljust(w) for v, w in zip(r, widths)))
    return "\n".join(out)


def agg_row(name, a):
    return [name, a["calls"], fmt_n(a["input_tokens"]), fmt_n(a["cache_read_tokens"]),
            fmt_n(a["output_tokens"]), fmt_pct(a["cache_hit_rate"]),
            fmt_usd(a.get("cost_usd")),
            fmt_f(a["latency_p50_s"], "s"), fmt_f(a["tps_p50"]), fmt_f(a["tps_weighted"])]


AGG_HEADERS = ["", "calls", "input", "cache_read", "output", "cache_hit",
               "est_cost", "lat_p50", "tps_p50", "tps_wavg"]


def print_text(report, top_conversations=10, recent=15):
    o = report["overall"]
    print("== Antigravity token stats ==")
    print(f"model calls: {o['calls']}   total tokens: {fmt_n(o['total_tokens'])}   "
          f"est. API cost: {fmt_usd(o.get('cost_usd'))} (cache saved: {fmt_usd(o.get('cache_saved_usd'))})")
    print(f"input (uncached): {fmt_n(o['input_tokens'])}   cache_read: {fmt_n(o['cache_read_tokens'])}"
          f"   output: {fmt_n(o['output_tokens'])}   cache hit rate: {fmt_pct(o['cache_hit_rate'])}")
    print(f"latency p50/p90: {fmt_f(o['latency_p50_s'], 's')} / {fmt_f(o['latency_p90_s'], 's')}"
          f"   TPS p50: {fmt_f(o['tps_p50'])}   TPS weighted: {fmt_f(o['tps_weighted'])}"
          f"   (timed calls: {o['timed_calls']})")
    print()
    print("-- by model --")
    print(table(["model"] + AGG_HEADERS[1:], [agg_row(k, v) for k, v in
                sorted(report["by_model"].items(), key=lambda kv: -kv[1]["total_tokens"])]))
    print()
    print("-- by day --")
    print(table(["day"] + AGG_HEADERS[1:], [agg_row(k, v) for k, v in report["by_day"].items()]))
    print()
    print(f"-- conversations (latest {top_conversations}) --")
    rows = []
    for cid, a in list(report["by_conversation"].items())[:top_conversations]:
        rows.append([cid[:8], a["last_active"], a["calls"], fmt_n(a["total_tokens"]),
                     fmt_pct(a["cache_hit_rate"]), fmt_f(a["tps_weighted"]), a["title"][:40]])
    print(table(["id", "last_active", "calls", "tokens", "cache_hit", "tps", "first request"], rows))
    print()
    print(f"-- recent calls (last {recent}) --")
    rows = []
    for c in report["calls"][-recent:]:
        t = parse_ts(c["time"])
        rows.append([t.astimezone().strftime("%m-%d %H:%M:%S") if t else "-", c["conversation"][:8],
                     c["step"], c["model"], fmt_n(c["input_tokens"]), fmt_n(c["cache_read_tokens"]),
                     fmt_n(c["output_tokens"]), fmt_f(c["latency_s"], "s"), fmt_f(c["tps"])])
    print(table(["time", "conv", "step", "model", "input", "cache", "output", "latency", "tps"], rows))
    print()
    print("note: TTFT is not recorded; latency/TPS are end-to-end estimates (1s resolution).")


# ----------------------------------------------------------------------------
# HTML dashboard
# ----------------------------------------------------------------------------

def render_html(report):
    e = html.escape
    o = report["overall"]

    def card(label, value, sub=""):
        return (f'<div class="card"><div class="label">{e(label)}</div>'
                f'<div class="value">{e(value)}</div><div class="sub">{e(sub)}</div></div>')

    cards = "".join([
        card("Model calls", str(o["calls"]), f"{o['timed_calls']} with latency"),
        card("Total tokens", fmt_n(o["total_tokens"])),
        card("Input (uncached)", fmt_n(o["input_tokens"])),
        card("Cache read", fmt_n(o["cache_read_tokens"])),
        card("Output", fmt_n(o["output_tokens"])),
        card("Cache hit rate", fmt_pct(o["cache_hit_rate"])),
        card("Latency p50 / p90", f"{fmt_f(o['latency_p50_s'], 's')} / {fmt_f(o['latency_p90_s'], 's')}",
             "end-to-end, incl. TTFT"),
        card("TPS (p50 / weighted)", f"{fmt_f(o['tps_p50'])} / {fmt_f(o['tps_weighted'])}",
             "output tokens / latency"),
    ])

    # Stacked daily bar chart (SVG)
    days = list(report["by_day"].items())
    chart = ""
    if days:
        w, h, pad_l, pad_b = 900, 240, 60, 30
        maxv = max(a["total_tokens"] for _, a in days) or 1
        slot = (w - pad_l) / len(days)
        bw = max(4, min(48, slot * 0.6))
        parts = []
        for frac in (0, 0.5, 1):
            y = (h - pad_b) * (1 - frac) + 5
            parts.append(f'<line x1="{pad_l}" x2="{w}" y1="{y:.1f}" y2="{y:.1f}" class="grid"/>'
                         f'<text x="{pad_l - 6}" y="{y + 4:.1f}" class="axis" text-anchor="end">'
                         f'{fmt_n(maxv * frac)}</text>')
        for i, (day, a) in enumerate(days):
            x = pad_l + slot * i + (slot - bw) / 2
            y = h - pad_b + 5
            for key, cls in (("cache_read_tokens", "c-cache"), ("input_tokens", "c-input"),
                             ("output_tokens", "c-output")):
                bh = (h - pad_b) * a[key] / maxv
                y -= bh
                parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                             f'class="{cls}"><title>{e(day)} {key}: {a[key]:,}</title></rect>')
            if len(days) <= 31 or i % max(1, len(days) // 15) == 0:
                parts.append(f'<text x="{x + bw / 2:.1f}" y="{h + 2}" class="axis" '
                             f'text-anchor="middle">{e(day[5:])}</text>')
        chart = (f'<svg viewBox="0 0 {w} {h + 10}" class="chart">{"".join(parts)}</svg>'
                 '<div class="legend"><span class="sw c-cache"></span>cache read'
                 '<span class="sw c-input"></span>input (uncached)'
                 '<span class="sw c-output"></span>output</div>')

    def agg_table(title, first_col, data, extra=None):
        head = "".join(f"<th>{e(h)}</th>" for h in
                       [first_col, "calls", "input", "cache read", "output", "cache hit",
                        "lat p50", "lat p90", "TPS p50", "TPS wavg"] + ([extra[0]] if extra else []))
        rows = []
        for k, a in data:
            hit = a["cache_hit_rate"] or 0
            cells = [e(str(k)), a["calls"], fmt_n(a["input_tokens"]), fmt_n(a["cache_read_tokens"]),
                     fmt_n(a["output_tokens"]),
                     f'<div class="bar"><span style="width:{hit * 100:.0f}%"></span></div>{fmt_pct(a["cache_hit_rate"])}',
                     fmt_f(a["latency_p50_s"], "s"), fmt_f(a["latency_p90_s"], "s"),
                     fmt_f(a["tps_p50"]), fmt_f(a["tps_weighted"])]
            if extra:
                cells.append(e(str(extra[1](k, a))))
            rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
        return f"<h2>{e(title)}</h2><table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"

    models = sorted(report["by_model"].items(), key=lambda kv: -kv[1]["total_tokens"])
    convs = [(cid[:8], a) for cid, a in report["by_conversation"].items()]
    conv_titles = {cid[:8]: a for cid, a in report["by_conversation"].items()}

    call_rows = []
    for c in reversed(report["calls"][-200:]):
        t = parse_ts(c["time"])
        call_rows.append("<tr>" + "".join(f"<td>{v}</td>" for v in [
            e(t.astimezone().strftime("%m-%d %H:%M:%S") if t else "-"), e(c["conversation"][:8]),
            c["step"], e(c["model"]), fmt_n(c["input_tokens"]), fmt_n(c["cache_read_tokens"]),
            fmt_n(c["output_tokens"]),
            fmt_pct(c["cache_read_tokens"] / c["prompt_tokens"] if c["prompt_tokens"] else None),
            fmt_f(c["latency_s"], "s"), fmt_f(c["tps"]),
            ("tool" if c["tool_call"] else "reply") + (" · think" if c["thinking"] else ""),
        ]) + "</tr>")

    notes = "".join(f"<li>{e(n)}</li>" for n in report["notes"])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Antigravity Token Stats</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root {{ --bg:#fff; --fg:#1f1f1f; --muted:#666; --card:#f5f7fa; --line:#e3e6ea;
        --cache:#34a853; --input:#4285f4; --output:#fbbc04; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --bg:#16181c; --fg:#e8eaed; --muted:#9aa0a6; --card:#22252b; --line:#33373e; }}
}}
body {{ background:var(--bg); color:var(--fg); font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;
       margin:0; padding:24px 32px; }}
h1 {{ margin:0 0 4px; font-size:22px; }} h2 {{ margin:28px 0 10px; font-size:16px; }}
.meta {{ color:var(--muted); margin-bottom:18px; }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(190px,1fr)); gap:12px; }}
.card {{ background:var(--card); border-radius:10px; padding:12px 14px; }}
.label {{ color:var(--muted); font-size:12px; }} .value {{ font-size:22px; font-weight:600; }}
.sub {{ color:var(--muted); font-size:11px; min-height:14px; }}
table {{ border-collapse:collapse; width:100%; font-size:13px; }}
th, td {{ text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); white-space:nowrap; }}
th {{ color:var(--muted); font-weight:500; position:sticky; top:0; background:var(--bg); }}
.scroll {{ max-height:520px; overflow:auto; }}
.chart {{ width:100%; max-width:980px; }} .grid {{ stroke:var(--line); }}
.axis {{ fill:var(--muted); font-size:11px; }}
.c-cache {{ fill:var(--cache); background:var(--cache); }} .c-input {{ fill:var(--input); background:var(--input); }}
.c-output {{ fill:var(--output); background:var(--output); }}
.legend {{ color:var(--muted); font-size:12px; }}
.sw {{ display:inline-block; width:10px; height:10px; border-radius:2px; margin:0 4px 0 14px; }}
.bar {{ display:inline-block; width:60px; height:6px; background:var(--line); border-radius:3px;
        margin-right:6px; vertical-align:middle; overflow:hidden; }}
.bar span {{ display:block; height:100%; background:var(--cache); }}
ul.notes {{ color:var(--muted); font-size:12px; }}
</style></head><body>
<h1>Antigravity Token Stats</h1>
<div class="meta">Generated {e(report['generated_at'])} · {len(report['by_conversation'])} conversations</div>
<div class="cards">{cards}</div>
<h2>Tokens per day</h2>{chart}
{agg_table("By model", "model", models)}
{agg_table("By day", "day", list(report["by_day"].items()))}
{agg_table("By conversation", "id", convs, ("first request", lambda k, a: conv_titles[k]["title"]))}
<h2>Recent model calls (latest 200)</h2>
<div class="scroll"><table><thead><tr>
<th>time</th><th>conv</th><th>step</th><th>model</th><th>input</th><th>cache read</th><th>output</th>
<th>cache hit</th><th>latency</th><th>TPS</th><th>kind</th></tr></thead>
<tbody>{''.join(call_rows)}</tbody></table></div>
<h2>Notes</h2><ul class="notes">{notes}</ul>
</body></html>"""


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------

def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Antigravity token / cache / latency stats")
    ap.add_argument("--root", type=Path, default=default_root(),
                    help="brain directory (default: ~/.gemini/antigravity/brain or $AGY_BRAIN_DIR)")
    ap.add_argument("--conversation", "-c", help="conversation id (prefix) to restrict to")
    ap.add_argument("--days", type=float, help="only include calls from the last N days")
    ap.add_argument("--html", type=Path, help="write an HTML dashboard to this path")
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    ap.add_argument("--recent", type=int, default=15, help="recent calls to list in text mode")
    args = ap.parse_args(argv)

    if not args.root.is_dir():
        print(f"brain directory not found: {args.root}", file=sys.stderr)
        return 1
    since = datetime.now(timezone.utc) - timedelta(days=args.days) if args.days else None
    calls, convs = load(args.root, args.conversation, since)
    if not calls:
        print("no model calls found", file=sys.stderr)
        return 1
    report = build_report(calls, convs)

    if args.html:
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_html(report), encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_text(report, recent=args.recent)
        if args.html:
            print(f"\nHTML dashboard: {args.html.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
