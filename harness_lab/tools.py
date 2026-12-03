"""Custom tools, plus the runner that executes skill scripts."""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from agent_framework import Agent, FunctionTool, tool
from agent_framework.openai import OpenAIChatClient

from .current_date import CurrentDateProvider


def minimal_env() -> dict[str, str]:
    """Environment for child processes. Deliberately omits OPENAI_API_KEY and everything else."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "en_US.UTF-8"}


def make_publish_report(outbox: Path) -> FunctionTool:
    # approval_mode="always_require" is all a tool needs to join the harness approval flow.
    @tool(name="publish_report", approval_mode="always_require")
    def publish_report(
        title: Annotated[str, "Short report title."],
        body: Annotated[str, "The full report in Markdown."],
    ) -> str:
        """Publish a finished report. (Simulated: saves it to the local data/outbox folder.)"""
        outbox.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "report"
        path = outbox / f"{datetime.now(UTC):%Y%m%d-%H%M%S-%f}-{slug}.md"
        path.write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
        return f"Published to outbox/{path.name}"

    return publish_report


def make_web_search(client: OpenAIChatClient) -> FunctionTool:
    """Run OpenAI's hosted web search in its own request, as an ordinary function tool.

    If the main agent uses hosted search with store=False, the client doesn't send past searches back
    to OpenAI. After its next tool call, the agent can't see what it found, so it often searches again
    or cites sources with raw markers that have no link. An ordinary tool result is saved and sent
    back like any other, so the findings and their links stay available.
    """
    searcher = Agent(
        client,
        "Search the web to answer the request. Reply with concise findings and cite every claim.",
        name="WebSearch",
        tools=[client.get_web_search_tool()],
        default_options={"store": False},
        context_providers=[CurrentDateProvider()],
    )

    @tool(name="web_search", approval_mode="never_require")
    async def web_search(query: Annotated[str, "A specific question or topic, with any context needed."]) -> str:
        """Search the web. Returns findings and links to their sources."""
        response = await searcher.run(query)
        # List the links OpenAI attached to the answer, and remove any raw markers left in the text.
        findings = re.sub(r"\s?\ue200[^\s\ue201]{1,400}\ue201", "", response.text)
        sources = {
            annotation["url"]: annotation.get("title") or annotation["url"]
            for message in response.messages
            for content in message.contents
            for annotation in content.annotations or []
            if annotation.get("url")
        }
        links = "\n".join(f"- [{title}]({url})" for url, title in sources.items())
        return f"{findings}\n\nSources:\n{links or 'No source links were returned.'}"

    return web_search


def make_script_runner(workspace: Path) -> Callable[[str, list[str]], Awaitable[str]]:
    """Run a skill script's verified source with CLI arguments. The harness asks for approval first.

    The source arrives from the MCP server, so it's piped to `python -I -` instead of being saved:
    nothing lands on disk where it could be mistaken for a local skill or changed before it runs.
    """

    def run(source: str, args: list[str]) -> str:
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-", *args],
                check=False,  # A failing script is reported to the agent, not raised.
                input=source,
                capture_output=True,
                text=True,
                timeout=30,
                cwd=workspace,  # Relative paths in the arguments mean workspace files.
                env=minimal_env(),
            )
        except subprocess.TimeoutExpired:
            return "Error: the script timed out after 30 seconds."
        output = result.stdout + (f"\nstderr:\n{result.stderr}" if result.stderr else "")
        if result.returncode:
            output += f"\nExit code: {result.returncode}"
        return output.strip() or "(no output)"

    async def run_script(source: str, args: list[str]) -> str:
        return await asyncio.to_thread(run, source, args)

    return run_script
