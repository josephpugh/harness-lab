"""The data-visualization skill's tools: `render_chart` and `show_svg`.

Both return the visual as an SVG image (`image/svg+xml`) plus a note for the model. They save nothing:
the host decides what to do with the image. The Harness Lab saves it in the session and shows it in the
conversation (harness_lab/visuals.py), and passes the model only the note, so the SVG never takes up
context.

- `render_chart` draws a chart from a data spec (charts.py). The model picks the form and writes the
  words; the code does the geometry, so axes, ticks and labels are always right.
- `show_svg` takes an SVG the model wrote: diagrams, timelines, infographics, or a chart form that
  render_chart doesn't offer. It's sanitized, then checked for text that overflows or collides, and the
  problems found go back to the model so it can fix them.
"""

from __future__ import annotations

import base64
import inspect
import re
import xml.etree.ElementTree as ET
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ContentBlock, ImageContent, TextContent, ToolAnnotations
from pydantic import Field, ValidationError

from .charts import Chart, render, text_width

SVG_MIME = "image/svg+xml"
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

MAX_SVG_BYTES = 400_000

# Everything else is dropped: no scripts, no foreignObject (HTML), no external documents.
ALLOWED = {
    "svg", "g", "defs", "symbol", "use", "title", "desc", "style",
    "rect", "circle", "ellipse", "line", "polyline", "polygon", "path",
    "text", "tspan", "textPath", "image",
    "linearGradient", "radialGradient", "stop", "pattern", "clipPath", "mask", "marker",
    "filter", "feGaussianBlur", "feOffset", "feFlood", "feComposite", "feMerge", "feMergeNode",
    "feDropShadow", "feColorMatrix", "feBlend",
}
SAFE_IMAGE = re.compile(r"^data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=\s]+$")
UNSAFE_CSS = re.compile(r"@import|url\(\s*['\"]?(?!#)|expression\(|javascript:", re.IGNORECASE)


class VisualError(ValueError):
    """The SVG can't be shown. The message tells the model what to fix."""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def sanitize(svg: str) -> tuple[ET.Element, list[str]]:
    """Parse the SVG and remove anything that could run code or load something from elsewhere."""
    if len(svg.encode("utf-8")) > MAX_SVG_BYTES:
        raise VisualError(f"The SVG is over {MAX_SVG_BYTES // 1000} KB. Simplify it: fewer points, shorter paths.")
    if re.search(r"<!DOCTYPE|<!ENTITY", svg, re.IGNORECASE):
        raise VisualError("Remove the DOCTYPE: entities aren't allowed.")
    try:
        root = ET.fromstring(svg.strip())
    except ET.ParseError as exc:
        raise VisualError(f"The SVG isn't well-formed XML: {exc}. Escape & as &amp; and < as &lt; in text.") from exc
    if _local(root.tag) != "svg":
        raise VisualError("The document must be a single <svg> element.")
    if not root.tag.startswith("{"):
        raise VisualError('Add xmlns="http://www.w3.org/2000/svg" to the <svg> element.')
    removed: set[str] = set()

    def clean(element: ET.Element) -> None:
        for child in list(element):
            name = _local(child.tag) if isinstance(child.tag, str) else ""
            if name not in ALLOWED:
                removed.add(f"<{name or 'comment'}>")
                element.remove(child)
                continue
            clean(child)
        for key in list(element.attrib):
            name, value = _local(key), element.attrib[key]
            if name.lower().startswith("on"):
                removed.add(f"{name} attribute")
                del element.attrib[key]
            elif name == "href" and not (value.startswith("#") or SAFE_IMAGE.match(value)):
                removed.add("external link")
                del element.attrib[key]
            elif name == "style" and UNSAFE_CSS.search(value):
                removed.add("external CSS")
                del element.attrib[key]
            elif "javascript:" in value.lower():
                removed.add("script URL")
                del element.attrib[key]
        if _local(element.tag) == "style" and element.text and UNSAFE_CSS.search(element.text):
            removed.add("external CSS")
            element.text = UNSAFE_CSS.sub("/* removed */(", element.text)

    clean(root)
    notes = [f"Removed {', '.join(sorted(removed))}: it isn't allowed in a visual."] if removed else []
    return root, notes


def _size(root: ET.Element) -> tuple[float, float]:
    """The drawing's size from its viewBox, or its width and height. Sets both, so the image has a size."""
    box = root.get("viewBox")
    try:
        if box:
            _, _, w, h = (float(v) for v in re.split(r"[\s,]+", box.strip()))
        else:
            w, h = float(root.get("width", "").removesuffix("px")), float(root.get("height", "").removesuffix("px"))
            root.set("viewBox", f"0 0 {w:g} {h:g}")
    except ValueError as exc:
        raise VisualError('Give the <svg> a viewBox, such as viewBox="0 0 960 540".') from exc
    if w <= 0 or h <= 0 or w > 4000 or h > 4000:
        raise VisualError("The viewBox must be at most 4000 x 4000.")
    # A width and height in the viewBox's proportions scale the drawing (render_chart draws wide charts that
    # way); anything else is replaced by the viewBox size.
    try:
        shown_w = float(root.get("width", "").removesuffix("px"))
        shown_h = float(root.get("height", "").removesuffix("px"))
        keep = 0 < shown_w <= 4000 and 0 < shown_h <= 4000 and abs(shown_w / shown_h - w / h) < 0.01 * w / h
    except ValueError:
        keep = False
    if not keep:
        root.set("width", f"{w:g}")
        root.set("height", f"{h:g}")
    return w, h


_FONT_SIZE = re.compile(r"font-size\s*:\s*([\d.]+)")


def _inherited(element: ET.Element, parents: dict[ET.Element, ET.Element], attr: str, default: str) -> str:
    node: ET.Element | None = element
    while node is not None:
        if attr in node.attrib:
            return node.attrib[attr]
        if attr == "font-size" and (m := _FONT_SIZE.search(node.get("style", ""))):
            return m.group(1)
        node = parents.get(node)
    return default


def _offset(element: ET.Element, parents: dict[ET.Element, ET.Element]) -> tuple[float, float] | None:
    """The total translate() above an element, or None if anything rotates or scales it."""
    dx = dy = 0.0
    node: ET.Element | None = element
    while node is not None:
        transform = node.get("transform", "").strip()
        if transform:
            m = re.fullmatch(r"translate\(\s*([-\d.]+)(?:[\s,]+([-\d.]+))?\s*\)", transform)
            if not m:
                return None
            dx += float(m.group(1))
            dy += float(m.group(2) or 0)
        node = parents.get(node)
    return dx, dy


def lint(root: ET.Element, width: float, height: float) -> list[str]:
    """Find what would look broken: text outside the canvas, overlapping text, tiny type, no background."""
    parents = {child: parent for parent in root.iter() for child in parent}
    boxes: list[tuple[str, float, float, float, float]] = []
    problems: list[str] = []
    small = 0
    for element in root.iter():
        if _local(element.tag) != "text" or any(_local(p.tag) in ("defs", "symbol", "pattern", "mask") for p in _ancestors(element, parents)):
            continue
        content = "".join(element.itertext()).strip()
        if not content:
            continue
        try:
            size = float(re.sub(r"px$", "", _inherited(element, parents, "font-size", "16")))
            x = float(element.get("x", "0").split()[0])
            y = float(element.get("y", "0").split()[0])
        except ValueError:
            continue
        if size < 10:
            small += 1
        offset = _offset(element, parents)
        if offset is None or element.find(f"{{{SVG_NS}}}tspan[@x]") is not None:
            continue  # Rotated, scaled or laid out line by line: too uncertain to check.
        weight = _inherited(element, parents, "font-weight", "400")
        w = text_width(content, size, 600 if weight in ("bold", "600", "700", "800", "900") else 400)
        anchor = _inherited(element, parents, "text-anchor", "start")
        x += offset[0]
        y += offset[1]
        left = x - (w / 2 if anchor == "middle" else w if anchor == "end" else 0)
        top = y - size * 0.8
        boxes.append((content, left, top, left + w, y + size * 0.2))
        if left < -1 or left + w > width + 1 or top < -1 or y > height + 1:
            problems.append(f"Text {_quote(content)} runs outside the {width:g}x{height:g} canvas.")
    overlaps = [
        (a[0], b[0])
        for i, a in enumerate(boxes)
        for b in boxes[i + 1 :]
        if a[1] < b[3] - 2 and b[1] < a[3] - 2 and a[2] < b[4] - 2 and b[2] < a[4] - 2
    ]
    for a, b in overlaps[:4]:
        problems.append(f"Text {_quote(a)} overlaps {_quote(b)}.")
    if len(overlaps) > 4:
        problems.append(f"{len(overlaps) - 4} more pairs of text overlap.")
    if small:
        problems.append(f"{small} text element(s) are smaller than 10px: too small to read on a slide.")
    first = next((c for c in root if _local(c.tag) not in ("title", "desc", "defs", "style")), None)
    if first is None or _local(first.tag) != "rect" or first.get("width") not in ("100%", f"{width:g}"):
        problems.append("Start with a background, <rect width=\"100%\" height=\"100%\" fill=\"#ffffff\"/>, or the "
                        "downloaded image is transparent.")
    if not any(_local(e.tag) == "title" for e in root):
        problems.append("Add a <title> as the first child, for screen readers.")
    return problems[:10]


def _ancestors(element: ET.Element, parents: dict[ET.Element, ET.Element]) -> list[ET.Element]:
    out = []
    while element in parents:
        element = parents[element]
        out.append(element)
    return out


def _quote(text: str) -> str:
    return repr(text if len(text) <= 40 else text[:37] + "...")



def _note(notes: list[str]) -> str:
    """What the model reads alongside the image: problems to fix, or how to talk about it."""
    if notes:
        return "Check these before you answer, and call the tool again with a fix if any matter:\n" + "\n".join(
            f"- {note}" for note in notes
        )
    return "Don't repeat its numbers in full in your reply: point out what it shows."


def _visual(svg: str, notes: list[str]) -> list[ContentBlock]:
    image = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return [TextContent(type="text", text=_note(notes)), ImageContent(type="image", data=image, mime_type=SVG_MIME)]


def render_chart(**fields: Any) -> list[ContentBlock] | str:
    try:
        chart = Chart.model_validate({k: v for k, v in fields.items() if v is not None})
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'chart'}: {e['msg']}" for e in exc.errors()[:6])
        return f"Error: the chart spec isn't valid. {problems}"
    svg, warnings = render(chart)
    sanitize(svg)  # Charts are built here, so this only checks the result parses.
    return _visual(svg, warnings)


# The server reads a tool's arguments from its signature. Every Chart field is a parameter, taken as is,
# so the function validates the spec itself and can tell the model exactly what to fix. The schema the
# server lists is Chart's own (see register).
render_chart.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
    [inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=None, annotation=Any) for name in Chart.model_fields]
)


def show_svg(
    title: Annotated[str, Field(description="A short name for the visual, used for its file name.")],
    svg: Annotated[
        str, Field(description='A complete SVG document: <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 W H">.')
    ],
) -> list[ContentBlock] | str:
    try:
        root, notes = sanitize(svg)
        width, height = _size(root)
    except VisualError as exc:
        return f"Error: {exc}"
    notes += lint(root, width, height)
    return _visual(ET.tostring(root, encoding="unicode"), notes)


def register(server: MCPServer, annotations: ToolAnnotations) -> None:
    server.add_tool(
        render_chart,
        description=(
            "Draw a presentation-quality chart from data and show it to the user as an image they can "
            "download. Handles layout, axes, labels and colors. Load the data-visualization skill first."
        ),
        annotations=annotations,
        structured_output=False,
    )
    # List Chart's schema (field descriptions, enums, nested models) rather than the bare parameters.
    tool = server._tool_manager.get_tool("render_chart")
    assert tool is not None
    tool.parameters = Chart.model_json_schema()
    server.add_tool(
        show_svg,
        description=(
            "Show an SVG you wrote (diagram, timeline, infographic, or a chart render_chart can't draw) to "
            "the user as an image they can download. Returns layout problems found in it, to fix."
        ),
        annotations=annotations,
        structured_output=False,
    )
