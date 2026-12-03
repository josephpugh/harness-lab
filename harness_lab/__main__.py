"""Run with: python -m harness_lab [--shell] [--port 8000], or the same with uv run in front."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import warnings
from dataclasses import replace

import uvicorn

from .config import Settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="harness_lab", description="Explore the Agent Framework harness.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--model", help="OpenAI model (default: OPENAI_MODEL or gpt-6.2-sol)")
    parser.add_argument("--context-window", type=int, help="compaction budget in tokens (min 20000; try 24000)")
    parser.add_argument(
        "--compaction",
        choices=["local", "openai"],
        help="who compacts the context: the framework (local, the default) or OpenAI's server-side compaction",
    )
    parser.add_argument("--shell", action="store_true", help="let the agent request shell commands on this machine")
    parser.add_argument("--mcp-url", help="MCP server URL (default: HARNESS_MCP_URL or port 8001)")
    args = parser.parse_args()

    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit("OPENAI_API_KEY is not set in this terminal.")

    # The app uses several experimental features on purpose. The README lists them.
    warnings.filterwarnings("ignore", message=r"\[[A-Z_]+\]", category=FutureWarning)

    settings = Settings(shell=args.shell)
    if args.model:
        settings = replace(settings, model=args.model)
    if args.mcp_url:
        settings = replace(settings, mcp_url=args.mcp_url)
    if args.context_window:
        settings = replace(settings, context_window=args.context_window)
    if args.compaction:
        settings = replace(settings, compaction=args.compaction)
    if settings.compaction not in ("local", "openai"):
        sys.exit("HARNESS_COMPACTION must be local or openai.")
    if settings.prompt_cache not in ("full", "basic"):
        sys.exit("HARNESS_PROMPT_CACHE must be full or basic.")
    # OpenAI counts the instructions and tool definitions too, about 10,000 tokens. A budget below twice
    # that would have it compacting on nearly every request.
    least = 20_000 if settings.compaction == "openai" else 4_000
    if settings.input_budget < least:
        sys.exit(
            f"The context window must be at least {settings.max_output_tokens + least} tokens"
            + (" with OpenAI compaction (try 40000)." if settings.compaction == "openai" else ".")
        )

    from .remote import RemoteServerError, check_reachable
    from .server import create_app

    try:
        asyncio.run(check_reachable(settings.mcp_url))
    except RemoteServerError as exc:
        sys.exit(str(exc))

    print(
        f"\n  Harness Lab: http://127.0.0.1:{args.port}\n  Model: {settings.model} | Shell: {settings.shell}"
        f" | Compaction: {settings.compaction}"
        f"\n  MCP server: {settings.mcp_url}\n"
    )
    # Localhost only. This app has no login, so don't expose it to a network. The short shutdown
    # timeout is needed because open event streams would otherwise keep the server running.
    uvicorn.run(
        create_app(settings), host="127.0.0.1", port=args.port, log_level="warning", timeout_graceful_shutdown=2
    )


if __name__ == "__main__":
    main()
