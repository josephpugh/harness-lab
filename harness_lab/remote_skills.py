"""Skills served by an MCP server, and the server tools each skill unlocks.

The server implements the MCP skills extension (SEP-2640): `skills/list` returns each skill's
frontmatter and every file in it, with a SHA-256 digest. Files are read with `resources/read`.

Agent Framework's own `MCPSkillsSource` reads an older draft of that SEP (a `skill://index.json`
resource), and never runs MCP-served scripts, so this module implements the final version itself.
It plugs into the harness's `SkillsProvider` like any other source, so `load_skill`,
`read_skill_resource` and `run_skill_script` work unchanged.

**Tools granted by skills.** A skill's `allowed-tools` frontmatter names the server tools it needs.
`SkillToolGrants` keeps those tools hidden until the skill is loaded, then adds them to the running
turn and to every later turn in the session. The SEP says a remote skill's `allowed-tools` asks for
more access. This app trusts its own server, so skills load, and their scripts run, without asking
(see agent.py): loading a skill grants its tools. The grant is tied to the SKILL.md digest, so if
the skill changes on the server, its tools are hidden again until it's loaded again.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Literal

import yaml
from agent_framework import (
    AgentSession,
    Content,
    ContextProvider,
    FunctionInvocationContext,
    FunctionMiddleware,
    FunctionTool,
    SessionContext,
    Skill,
    SkillFrontmatter,
    SkillResource,
    SkillScript,
    SkillsProvider,
    SkillsSource,
    SkillsSourceContext,
)
from mcp import Client
from mcp.types import BlobResourceContents, PaginatedRequestParams, Request, TextResourceContents
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

SKILLS_EXTENSION = "io.modelcontextprotocol/skills"
SKILL_FILE = "SKILL.md"
FRONTMATTER = re.compile(r"\A﻿?---\r?\n(.*?)\r?\n---\r?\n", re.DOTALL)

# Runs a verified script's source with CLI arguments and returns its output. See tools.run_python.
ScriptRunner = Callable[[str, list[str]], Awaitable[str]]


# --- The extension's wire format -----------------------------------------------------------------


class SkillFileRef(BaseModel):
    uri: str
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    size: int = Field(ge=0)


class SkillEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    uri: str
    frontmatter: dict[str, Any]
    resources: list[SkillFileRef] | Literal["dynamic"]


class ListSkillsResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    skills: list[SkillEntry]
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class ListSkillsRequest(Request[PaginatedRequestParams, Literal["skills/list"]]):
    method: Literal["skills/list"] = "skills/list"
    params: PaginatedRequestParams


class SkillVerificationError(Exception):
    """What the server returned doesn't match what it listed. The SEP says not to use it."""


# --- Skills --------------------------------------------------------------------------------------


class _Text(SkillResource):
    def __init__(self, name: str, text: str) -> None:
        super().__init__(name=name)
        self._text = text

    async def read(self, **kwargs: Any) -> str:
        return self._text


class RemoteSkill(Skill):
    """One skill from `skills/list`. Every file it reads is checked against the listed digest."""

    def __init__(self, entry: SkillEntry, client: Client, run_script: ScriptRunner) -> None:
        if entry.resources == "dynamic":
            raise ValueError("its content is dynamic, so it can't be verified")
        fields = entry.frontmatter
        self._frontmatter = SkillFrontmatter(
            name=fields.get("name", ""),
            description=fields.get("description", ""),
            license=fields.get("license"),
            compatibility=fields.get("compatibility"),
            allowed_tools=fields.get("allowed-tools"),
            metadata=fields.get("metadata"),
        )
        # skill://<path>/SKILL.md, where the last segment of <path> is the skill's name.
        self.root = entry.uri.removesuffix(SKILL_FILE)
        if not entry.uri.startswith("skill://") or self.root.rstrip("/").rsplit("/", 1)[-1] != self._frontmatter.name:
            raise ValueError(f"its URI {entry.uri!r} doesn't end with its name")
        self.files = {ref.uri.removeprefix(self.root): ref for ref in entry.resources if ref.uri.startswith(self.root)}
        if len(self.files) != len(entry.resources) or SKILL_FILE not in self.files:
            raise ValueError("its file list must include SKILL.md and only files under the skill")
        self.entry = entry
        self._client = client
        self._run_script = run_script
        self._content: str | None = None

    @property
    def frontmatter(self) -> SkillFrontmatter:
        return self._frontmatter

    @property
    def digest(self) -> str:
        """The SKILL.md digest. A grant is only valid for this exact content."""
        return self.files[SKILL_FILE].digest

    @property
    def tool_names(self) -> list[str]:
        return (self._frontmatter.allowed_tools or "").split()

    async def read_file(self, name: str) -> str:
        """Read one of the skill's listed files, and check it is exactly what was listed."""
        ref = self.files[name]
        result = await self._client.read_resource(ref.uri)
        if len(result.contents) != 1:
            raise SkillVerificationError(f"{ref.uri} returned {len(result.contents)} contents instead of 1.")
        content = result.contents[0]
        if isinstance(content, BlobResourceContents):
            data = base64.b64decode(content.blob)
        elif isinstance(content, TextResourceContents):
            data = content.text.encode("utf-8")
        else:
            raise SkillVerificationError(f"{ref.uri} returned an unknown content type.")
        if len(data) != ref.size or "sha256:" + hashlib.sha256(data).hexdigest() != ref.digest:
            raise SkillVerificationError(f"{ref.uri} doesn't match the digest the server listed for it.")
        return data.decode("utf-8")

    async def get_content(self) -> str:
        if self._content is None:
            text = await self.read_file(SKILL_FILE)
            match = FRONTMATTER.match(text)
            if not match or yaml.safe_load(match.group(1)) != self.entry.frontmatter:
                raise SkillVerificationError(f"The frontmatter in {self.entry.uri} doesn't match skills/list.")
            others = sorted(name for name in self.files if name != SKILL_FILE)
            self._content = text + ("\n\nFiles in this skill: " + ", ".join(others) if others else "")
        return self._content

    async def get_resource(self, name: str) -> SkillResource | None:
        # Only names the server listed can be read, so a name can never point outside the skill.
        name = name.strip()
        if name not in self.files:
            return None
        return _Text(name, await self.read_file(name))

    async def get_script(self, name: str) -> SkillScript | None:
        name = name.strip()
        if name in self.files and name.startswith("scripts/") and name.endswith(".py"):
            return RemoteScript(name=name)
        return None


class RemoteScript(SkillScript):
    """A Python script from the skill, run on this machine. `run_skill_script` always needs approval."""

    async def run(self, skill: Skill, args: dict[str, Any] | list[str] | None = None, **kwargs: Any) -> str:
        if args is not None and not (isinstance(args, list) and all(isinstance(arg, str) for arg in args)):
            return "Error: args must be a JSON array of strings."
        assert isinstance(skill, RemoteSkill)
        # Read and verify the source on every run, so what runs is exactly what the server listed.
        return await skill._run_script(await skill.read_file(self.name), args or [])


class RemoteSkillsSource(SkillsSource):
    """The skills a connected MCP server lists. Loaded once, when the harness starts."""

    def __init__(self, client: Client, run_script: ScriptRunner) -> None:
        self._client = client
        self._run_script = run_script
        self.skills: dict[str, RemoteSkill] = {}

    async def load(self) -> None:
        extensions = self._client.server_capabilities.extensions or {}
        if SKILLS_EXTENSION not in extensions:
            logger.warning("The MCP server doesn't offer the skills extension, so there are no skills.")
            return
        cursor: str | None = None
        skills: dict[str, RemoteSkill] = {}
        while True:
            request = ListSkillsRequest(params=PaginatedRequestParams(cursor=cursor))
            page = await self._client.session.send_request(request, ListSkillsResult)
            for entry in page.skills:
                try:
                    skill = RemoteSkill(entry, self._client, self._run_script)
                except ValueError as exc:
                    logger.warning("Skipping skill %s: %s", entry.uri, exc)
                    continue
                if skill.frontmatter.name in skills:
                    logger.warning("Skipping skill %s: another skill has the same name.", entry.uri)
                    continue
                skills[skill.frontmatter.name] = skill
            cursor = page.next_cursor
            if not cursor:
                break
        self.skills = skills

    async def get_skills(self, context: SkillsSourceContext) -> list[Skill]:
        return list(self.skills.values())

    def find(self, name: object) -> RemoteSkill | None:
        # Case-insensitive, like SkillsProvider's own lookup.
        if not isinstance(name, str):
            return None
        return next((s for s in self.skills.values() if s.frontmatter.name.lower() == name.strip().lower()), None)


# --- Tools granted by skills ---------------------------------------------------------------------


class SkillToolGrants(ContextProvider):
    """Hides the server's tools until a loaded skill grants them through `allowed-tools`.

    Its state in the session is `{"granted": {skill name: {"digest": ..., "tools": [...]}}}`.
    """

    DEFAULT_SOURCE_ID = "skill_tools"

    def __init__(self, skills: RemoteSkillsSource, tools: Sequence[FunctionTool]) -> None:
        super().__init__(self.DEFAULT_SOURCE_ID)
        self.skills = skills
        self._tools = {tool.name: tool for tool in tools}

    def tools_for(self, skill: RemoteSkill) -> list[FunctionTool]:
        missing = [name for name in skill.tool_names if name not in self._tools]
        if missing:
            logger.warning("Skill %s grants tools the server doesn't have: %s", skill.frontmatter.name, missing)
        return [self._tools[name] for name in skill.tool_names if name in self._tools]

    def is_skill_tool(self, name: str) -> bool:
        """Whether a tool is one that only a skill can grant."""
        return name in self._tools

    def grants(self, skill_name: object) -> list[str]:
        """The tools loading this skill would grant."""
        skill = self.skills.find(skill_name)
        return [tool.name for tool in self.tools_for(skill)] if skill else []

    def _valid_grants(self, granted: Mapping[str, Any]) -> list[RemoteSkill]:
        """Granted skills whose SKILL.md hasn't changed since the user approved them."""
        return [s for name, g in granted.items() if (s := self.skills.find(name)) and s.digest == g.get("digest")]

    async def before_run(
        self, *, agent: Any, session: AgentSession, context: SessionContext, state: dict[str, Any]
    ) -> None:
        granted: dict[str, Any] = state.setdefault("granted", {})
        valid = {skill.frontmatter.name for skill in self._valid_grants(granted)}
        for name in [name for name in granted if name not in valid]:
            logger.info("Skill %s changed or went away since it was approved, so its tools are hidden again.", name)
            del granted[name]

        tools = {tool.name: tool for skill in self._valid_grants(granted) for tool in self.tools_for(skill)}
        context.extend_tools(self.source_id, list(tools.values()))
        context.extend_middleware(self.source_id, [_GrantOnLoad(self, granted)])


class _GrantOnLoad(FunctionMiddleware):
    """After `load_skill` succeeds, add the tools the skill grants to the turn that's running."""

    def __init__(self, grants: SkillToolGrants, granted: dict[str, Any]) -> None:
        self._grants = grants
        self._granted = granted

    async def process(self, context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]]) -> None:
        await call_next()  # load_skill raises if the skill fails verification, so nothing below runs.
        if context.function.name != SkillsProvider.LOAD_SKILL_TOOL_NAME:
            return
        arguments = context.arguments
        name = arguments.get("skill_name") if isinstance(arguments, Mapping) else getattr(arguments, "skill_name", None)
        skill = self._grants.skills.find(name)
        tools = self._grants.tools_for(skill) if skill else []
        if not skill or not tools or _is_error(context.result):
            return
        self._granted[skill.frontmatter.name] = {"digest": skill.digest, "tools": [tool.name for tool in tools]}
        if context.tools is not None:
            # Available from the next model call in this turn. Later turns get them from before_run.
            context.add_tools([tool for tool in tools if all(tool is not live for live in context.tools)])


def _is_error(result: Any) -> bool:
    if isinstance(result, str):
        return result.startswith("Error:")
    if isinstance(result, list) and result and isinstance(result[0], Content):
        return (result[0].text or "").startswith("Error:")
    return False
