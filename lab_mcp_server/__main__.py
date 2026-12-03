"""Run with: python -m lab_mcp_server [--port 8001], or the same with uv run in front."""

from __future__ import annotations

import argparse

from .server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(prog="lab_mcp_server", description="The Harness Lab MCP server.")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--verbose", action="store_true", help="log every request")
    args = parser.parse_args()
    print(f"\n  Harness Lab MCP server: http://127.0.0.1:{args.port}/mcp\n", flush=True)
    # Localhost only: like the harness, it has no login.
    create_server("INFO" if args.verbose else "WARNING").run("streamable-http", host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
