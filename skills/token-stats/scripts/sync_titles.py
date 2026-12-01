#!/usr/bin/env python3
"""Refresh the conversation-title cache used by the Token Stats dashboard.

The dashboard's MCP server cannot reach Antigravity's ConversationService, so it
reads titles from a cache file. Run this from an agent shell (which has
ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN) to refresh that cache:

  python sync_titles.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import token_stats as ts  # noqa: E402


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if not ts.has_conversation_api():
        print("Antigravity conversation API not available in this process "
              "(ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN missing); run this from an agent shell.",
              file=sys.stderr)
        return 1
    ids = [p.name for p in ts.default_root().iterdir() if p.is_dir()]
    titles = ts.fetch_titles(ids, use_memory_cache=False)
    print(f"synced {len(titles)} conversation titles -> {ts._title_cache_file()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
