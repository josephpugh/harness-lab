"""The MCP skills extension (SEP-2640, Final): `skills/list`, `skills/get` and a `skill://` resource per file.

Each skill is a folder with a SKILL.md. Every file in it is served as `skill://<name>/<path>`, and the two
methods return each skill's frontmatter and a complete list of its files with their SHA-256 digests,
so hosts can check that what they read is what was listed.
"""

from __future__ import annotations

import hashlib
import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from mcp import MCPError
from mcp.server.context import ServerRequestContext
from mcp.server.extension import Extension, MethodBinding, ResourceBinding
from mcp.server.mcpserver.resources import TextResource
from mcp.types import INVALID_PARAMS, PaginatedRequestParams, RequestParams

IDENTIFIER = "io.modelcontextprotocol/skills"
SCHEME = "skill://"
# The SEP's limits. Servers shouldn't serve a skill above either.
MAX_FILES = 512
MAX_BYTES = 16 * 1024 * 1024
FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.DOTALL)
MIME_TYPES = {".md": "text/markdown", ".py": "text/x-python", ".csv": "text/csv", ".json": "application/json"}


class GetSkillParams(RequestParams):
    uri: str


@dataclass(frozen=True)
class SkillFile:
    uri: str
    text: str
    mime_type: str

    @property
    def size(self) -> int:
        return len(self.text.encode("utf-8"))

    @property
    def digest(self) -> str:
        # The digest covers the exact bytes resources/read returns: UTF-8 text.
        return "sha256:" + hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SkillPackage:
    name: str
    frontmatter: dict[str, Any]
    files: list[SkillFile]

    @property
    def uri(self) -> str:
        return f"{SCHEME}{self.name}/SKILL.md"

    def entry(self) -> dict[str, Any]:
        return {
            "uri": self.uri,
            "frontmatter": self.frontmatter,
            "resources": [{"uri": f.uri, "digest": f.digest, "size": f.size} for f in self.files],
        }


def load_skill(directory: Path) -> SkillPackage:
    text = (directory / "SKILL.md").read_text(encoding="utf-8")
    match = FRONTMATTER.match(text)
    if not match:
        raise ValueError(f"{directory}/SKILL.md has no YAML frontmatter.")
    frontmatter = yaml.safe_load(match.group(1))
    name = frontmatter.get("name")
    if name != directory.name:
        raise ValueError(f"The skill in {directory} is named {name!r}; the folder and the name must match.")
    files = []
    for path in sorted(p for p in directory.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        relative = path.relative_to(directory).as_posix()
        mime_type = MIME_TYPES.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "text/plain"
        files.append(SkillFile(f"{SCHEME}{name}/{relative}", path.read_text(encoding="utf-8"), mime_type))
    if len(files) > MAX_FILES or sum(f.size for f in files) > MAX_BYTES:
        raise ValueError(f"The skill {name!r} is larger than the SEP allows.")
    return SkillPackage(name, frontmatter, files)


class SkillsExtension(Extension):
    identifier = IDENTIFIER

    def __init__(self, skills_dir: Path) -> None:
        self.skills = [load_skill(d) for d in sorted(skills_dir.iterdir()) if (d / "SKILL.md").is_file()]
        self._by_uri = {skill.uri: skill for skill in self.skills}

    def settings(self) -> dict[str, Any]:
        return {}  # No `directoryRead`: hosts read files by the URIs the entries list.

    def resources(self) -> list[ResourceBinding]:
        return [
            ResourceBinding(
                TextResource(
                    uri=file.uri,
                    name=f"{skill.name}/{file.uri.removeprefix(f'{SCHEME}{skill.name}/')}",
                    # The SEP says SKILL.md's name and description should come from its frontmatter.
                    description=skill.frontmatter["description"] if file.uri == skill.uri else None,
                    mime_type=file.mime_type,
                    text=file.text,
                )
            )
            for skill in self.skills
            for file in skill.files
        ]

    def methods(self) -> list[MethodBinding]:
        return [
            MethodBinding("skills/list", PaginatedRequestParams, self._list),
            MethodBinding("skills/get", GetSkillParams, self._get),
        ]

    async def _list(self, ctx: ServerRequestContext[Any, Any], params: PaginatedRequestParams) -> dict[str, Any]:
        # Two skills fit in one page, so there is never a nextCursor.
        return {"resultType": "complete", "skills": [skill.entry() for skill in self.skills]}

    async def _get(self, ctx: ServerRequestContext[Any, Any], params: GetSkillParams) -> dict[str, Any]:
        skill = self._by_uri.get(params.uri)
        if skill is None:
            raise MCPError(code=INVALID_PARAMS, message=f"Unknown skill {params.uri!r}.", data={"uri": params.uri})
        return {"resultType": "complete", "skill": skill.entry()}
