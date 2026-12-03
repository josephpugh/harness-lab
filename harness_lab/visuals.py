"""Visuals the agent shows the user: charts and SVG from the data-visualization skill's tools.

The tools (`render_chart` and `show_svg`) run on the MCP server (lab_mcp_server/visuals.py) and return the
visual as an SVG image. `ShowVisuals` takes that image out of the result before the model sees it, saves it
as an .svg file in data/visuals/<session id>/, and tells the model it was shown. The UI finds the file name
in the result and shows the image in the conversation, where the browser can save it or download it as SVG
or PNG. Any tool that returns an SVG image is shown the same way.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path

from agent_framework import Content, FunctionInvocationContext, FunctionMiddleware

from .telemetry import current_session_id

SVG_MIME = "image/svg+xml"
# What the tool result says, and the UI looks for, to show the visual: "Shown to the user as <name>".
SHOWN = "Shown to the user as "
NAME = re.compile(r"^\d{2,4}-[a-z0-9-]{1,60}\.svg$")
_SVG_TAG = re.compile(r"<svg\b[^>]*>")


class VisualStore:
    """Saves visuals as files, one folder per session. File names are what the UI uses to fetch them."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def folder(self, session_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", session_id):
            raise ValueError("Bad session id.")
        return self.root / session_id

    def save(self, session_id: str, title: str, svg: str) -> str:
        folder = self.folder(session_id)
        folder.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].strip("-") or "visual"
        number = len(list(folder.glob("*.svg"))) + 1
        name = f"{number:02d}-{slug}.svg"
        (folder / name).write_text(svg, encoding="utf-8")
        return name

    def path(self, session_id: str, name: str) -> Path | None:
        if not NAME.fullmatch(name):
            return None
        path = self.folder(session_id) / name
        return path if path.is_file() else None

    def delete_session(self, session_id: str) -> None:
        folder = self.folder(session_id)
        if folder.is_dir():
            for file in folder.glob("*.svg"):
                file.unlink()
            folder.rmdir()



def _size(svg: str) -> str:
    """" (960x540)", from the <svg> element's width and height, or "" if it doesn't give them."""
    tag = _SVG_TAG.search(svg)
    found = [re.search(rf'\s{attr}="([\d.]+)"', tag.group(0)) if tag else None for attr in ("width", "height")]
    return f" ({float(found[0].group(1)):g}x{float(found[1].group(1)):g})" if found[0] and found[1] else ""


class ShowVisuals(FunctionMiddleware):
    """Saves the SVG images a tool returns and shows them to the user, instead of passing them to the model."""

    def __init__(self, store: VisualStore, session_id: Callable[[], str | None] = current_session_id.get) -> None:
        self._store = store
        self._session_id = session_id

    async def process(self, context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]]) -> None:
        await call_next()
        result = context.result
        if not isinstance(result, list):
            return
        images = [c for c in result if isinstance(c, Content) and c.type == "data" and c.media_type == SVG_MIME]
        if not images:
            return
        arguments = context.arguments
        title = arguments.get("title") if isinstance(arguments, Mapping) else getattr(arguments, "title", None)
        lines = []
        for image in images:
            svg = base64.b64decode((image.uri or "").split(",", 1)[-1]).decode("utf-8")
            name = self._store.save(self._session_id() or "unsorted", str(title or "visual"), svg)
            lines.append(f"{SHOWN}{name}{_size(svg)}. The user can download it as SVG or PNG.")
        notes = [c.text for c in result if isinstance(c, Content) and c.type == "text" and c.text]
        context.result = "\n".join(lines + notes)
