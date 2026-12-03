"""The connection to the MCP server that supplies the agent's instructions, skills and skill tools."""

from __future__ import annotations

import logging
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any, Literal

from agent_framework import FunctionTool, MCPStreamableHTTPTool
from mcp import Client
from mcp.types import TextResourceContents, Tool

from .remote_skills import RemoteSkillsSource, ScriptRunner

logger = logging.getLogger(__name__)

INSTRUCTIONS_URI = "harness://instructions/agent"


class RemoteServerError(Exception):
    """The MCP server couldn't be reached, or didn't offer what the harness needs."""


@dataclass
class RemoteServer:
    client: Client
    instructions: str
    skills: RemoteSkillsSource
    # Every tool the server offers. The agent only sees the ones a loaded skill grants.
    tools: list[FunctionTool]


def _approval(tool: Tool) -> Literal["always_require", "never_require"]:
    """Tools the server marks read-only run without asking; anything else asks first.

    Granting a tool (by loading the skill that lists it) makes it available, not pre-approved.
    """
    read_only = bool(tool.annotations and tool.annotations.read_only_hint)
    return "never_require" if read_only else "always_require"


async def check_reachable(url: str) -> None:
    """Fail early, with a clear message, if the server isn't running."""
    async with AsyncExitStack() as stack:
        await _open(url, stack)


async def _open(target: Any, stack: AsyncExitStack) -> Client:
    try:
        return await stack.enter_async_context(Client(target))
    except Exception as exc:
        raise RemoteServerError(
            f"Couldn't connect to the MCP server at {target}. Start it with: python -m lab_mcp_server (or uv run python -m lab_mcp_server)"
        ) from exc


async def connect(target: Any, stack: AsyncExitStack, run_script: ScriptRunner) -> RemoteServer:
    """Open one connection (closed with `stack`) and read everything the harness needs from it.

    `target` is the server's URL, or, in tests, an MCPServer object to connect to in-process.
    """
    client = await _open(target, stack)
    result = await client.read_resource(INSTRUCTIONS_URI)
    instructions = "\n".join(c.text for c in result.contents if isinstance(c, TextResourceContents)).strip()
    if not instructions:
        raise RemoteServerError(f"The MCP server's {INSTRUCTIONS_URI} resource is empty.")

    skills = RemoteSkillsSource(client, run_script)
    await skills.load()

    # Borrows the connection above (the tool never closes a client it didn't open). Prompts aren't used.
    mcp_tools = MCPStreamableHTTPTool(name="lab", mcp_client=client, load_prompts=False, approval_mode=_approval)
    await stack.enter_async_context(mcp_tools)
    tools = list(mcp_tools.functions)

    logger.info("MCP server: %d skills, %d tools", len(skills.skills), len(tools))
    return RemoteServer(client, instructions, skills, tools)
