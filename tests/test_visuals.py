"""Charts and SVG visuals: the MCP server's tools (lab_mcp_server/charts.py and visuals.py) and where the
harness keeps what they draw (harness_lab/visuals.py). No model calls, so these run without OPENAI_API_KEY.
test_mcp.py runs the whole path, from the tool call to the image the UI fetches."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from mcp.types import ImageContent, TextContent

from harness_lab.visuals import VisualStore
from lab_mcp_server.charts import Chart, Format, fmt, nice_ticks, render
from lab_mcp_server.visuals import _size, lint, render_chart, sanitize, show_svg

SPECS: dict[str, dict[str, Any]] = {
    "column": {
        "type": "column", "eyebrow": "Q2 review", "title": "North pulled ahead as South's sales fell",
        "subtitle": "Monthly revenue by region, USD", "categories": ["Jan", "Feb", "Mar", "Apr"],
        "series": [{"name": "North", "values": [10800, 12240, 14510, 15370]},
                   {"name": "South", "values": [11350, 10520, 9380, 9290]}],
        "format": {"unit": "currency"}, "source": "Source: sales.csv",
    },
    "stacked column": {
        "type": "column", "stacked": True, "title": "Gadgets now drive most of North's revenue",
        "categories": ["Jan", "Feb", "Mar", "Apr"],
        "series": [{"name": "Widget", "values": [6000, 6600, 7550, 7450]},
                   {"name": "Gadget", "values": [4800, 5640, 6960, 7920]}],
        "format": {"unit": "currency"},
    },
    "bar": {
        "type": "bar", "title": "Credit card debt costs the most interest", "sort": "desc", "highlight": "Credit card",
        "categories": ["Credit card", "Car loan", "Personal loan", "Student loan"],
        "series": [{"name": "Interest", "values": [1150, 410, 620, 280]}], "format": {"unit": "currency"},
    },
    "line": {
        "type": "line", "title": "Gadgets kept growing while widgets stalled", "subtitle": "Monthly revenue, USD",
        "categories": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
        "series": [{"name": "Gadgets", "values": [42, 45, 47, 52, 55, 61, 64, 70, 73, 79, 84, 92]},
                   {"name": "Widgets", "values": [60, 61, 63, 62, 64, 63, 61, 62, 60, 61, 59, 58]},
                   {"name": "Services", "values": [20, 22, 21, 25, 27, None, 30, 31, 33, 35, 34, 38]}],
        "format": {"unit": "currency", "suffix": "K"}, "highlight": "Gadgets",
        "annotations": [{"category": "Jun", "series": "Gadgets", "text": "New line launched"}],
    },
    "area": {
        "type": "area", "title": "Savings pass $50K in month 30", "categories": ["M0", "M6", "M12", "M18", "M24", "M30", "M36"],
        "series": [{"name": "Balance", "values": [0, 9400, 19800, 31000, 43200, 56400, 70500]}],
        "format": {"unit": "currency"}, "reference_lines": [{"value": 50000, "label": "Goal"}],
    },
    "scatter": {
        "type": "scatter", "title": "Bigger discounts didn't buy more volume", "x_label": "Discount", "y_label": "Units",
        "x_format": {"unit": "percent"}, "trendline": True,
        "points": [{"x": 2, "y": 120}, {"x": 4, "y": 135, "label": "Store 3"}, {"x": 9, "y": 105}, {"x": 15, "y": 115}],
    },
    "waterfall": {
        "type": "waterfall", "title": "Taxes take a fifth of a $95,000 salary",
        "steps": [{"label": "Gross salary", "value": 95000, "total": True}, {"label": "Federal tax", "value": -12100},
                  {"label": "Social Security", "value": -5890}, {"label": "Medicare", "value": -1378},
                  {"label": "Take-home", "total": True}],
        "format": {"unit": "currency"},
    },
    "segmented": {
        "type": "segmented", "title": "Housing is almost half of monthly spending",
        "categories": ["Housing", "Food", "Transport", "Savings", "Fun", "Other"],
        "series": [{"name": "Spend", "values": [2100, 750, 520, 600, 300, 230]}], "format": {"unit": "currency"},
    },
    "segmented rows": {
        "type": "segmented", "title": "South sells more gadgets", "categories": ["North", "South"],
        "series": [{"name": "Widget", "values": [27600, 15700]}, {"name": "Gadget", "values": [25320, 24840]}],
    },
    "kpi": {
        "type": "kpi", "title": "Revenue is up, but margins slipped",
        "tiles": [{"label": "Revenue", "value": 24660, "format": {"unit": "currency"}, "delta": 4.9,
                   "delta_label": "vs March", "trend": [21000, 22500, 22000, 23400, 23500, 24660]},
                  {"label": "Gross margin", "value": 38.2, "format": {"unit": "percent"}, "delta": -1.4,
                   "delta_label": "vs March"}],
    },
}


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("name", list(SPECS))
def test_every_chart_type_renders_without_layout_problems(name: str, theme: str) -> None:
    svg, warnings = render(Chart.model_validate({**SPECS[name], "theme": theme}))
    root, removed = sanitize(svg)
    width, height = _size(root)
    assert (warnings, removed, lint(root, width, height)) == ([], [], [])
    assert width == 960 and 240 <= height <= 900


def test_numbers_are_written_for_people() -> None:
    money, percent = Format(unit="currency"), Format(unit="percent")
    assert fmt(1284, money) == "$1,284"
    assert fmt(12_900, money) == "$12.9K"
    assert fmt(4_200_000, money) == "$4.2M"
    assert fmt(-350, money) == "−$350"
    assert fmt(12.5, percent, signed=True) == "+12.5%"
    assert fmt(95_000, money, compact=False) == "$95,000"
    assert nice_ticks(0, 15_370, 4) == [0, 5000, 10000, 15000, 20000]


def _visual(result: Any) -> tuple[str, str]:
    """A tool's note for the model, and the SVG it drew."""
    note, image = result
    assert isinstance(note, TextContent) and isinstance(image, ImageContent) and image.mime_type == "image/svg+xml"
    return note.text, base64.b64decode(image.data).decode("utf-8")


def test_a_bad_spec_comes_back_as_a_fix_for_the_model() -> None:
    result = render_chart(type="line", title="Trend", categories=["a", "b"], series=[{"name": "x", "values": [1]}])
    assert result == "Error: the chart spec isn't valid. chart: Value error, Series 'x' has 1 values for 2 categories."
    result = render_chart(type="scatter", title="Too many groups",
                          points=[{"x": i, "y": i, "series": str(i)} for i in range(4)])
    assert "at most 3 groups" in result
    note, svg = _visual(render_chart(**SPECS["bar"]))
    assert note == "Don't repeat its numbers in full in your reply: point out what it shows."
    assert svg.startswith('<svg xmlns="http://www.w3.org/2000/svg" width="960"')


def test_svg_is_sanitized_and_its_layout_problems_are_reported() -> None:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 400 200">'
        "<title>Test</title><script>alert(1)</script>"
        '<rect width="100%" height="100%" fill="#fff" onclick="steal()"/>'
        '<image href="https://example.com/track.png" width="10" height="10"/>'
        '<foreignObject><div xmlns="http://www.w3.org/1999/xhtml">html</div></foreignObject>'
        '<text x="390" y="20" font-size="16">This label runs off the edge</text>'
        '<text x="10" y="100" font-size="14">Revenue</text><text x="14" y="104" font-size="14">Costs</text>'
        '<g transform="translate(20,150)"><text font-size="9">tiny</text></g></svg>'
    )
    note, saved = _visual(show_svg(title="Test diagram!", svg=svg))
    assert note.splitlines() == [
        "Check these before you answer, and call the tool again with a fix if any matter:",
        "- Removed <foreignObject>, <script>, external link, onclick attribute: it isn't allowed in a visual.",
        "- Text 'This label runs off the edge' runs outside the 400x200 canvas.",
        "- Text 'Revenue' overlaps 'Costs'.",
        "- 1 text element(s) are smaller than 10px: too small to read on a slide.",
    ]
    for gone in ("script", "onclick", "example.com", "foreignObject", "html"):
        assert gone not in saved
    assert 'width="400" height="200"' in saved  # Set from the viewBox, so the image has a size.

    for bad, reason in (
        ('<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg"/>', "entities"),
        ("<svg><rect/></svg>", "xmlns"),
        ('<svg xmlns="http://www.w3.org/2000/svg"><rect></svg>', "well-formed"),
        ('<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>', "viewBox"),
    ):
        result = show_svg(title="x", svg=bad)
        assert isinstance(result, str) and result.startswith("Error:") and reason in result


def test_visual_files_stay_inside_their_session_folder(tmp_path: Path) -> None:
    store = VisualStore(tmp_path)
    name = store.save("abc", "Revenue: North vs South", "<svg/>")
    assert name == "01-revenue-north-vs-south.svg"
    assert store.path("abc", name) == tmp_path / "abc" / name
    for bad in ("../catalog.json", "01-x.svg/../../y.svg", "01-X.svg", "x.svg"):
        assert store.path("abc", bad) is None
    with pytest.raises(ValueError):
        store.folder("../elsewhere")
    store.delete_session("abc")
    assert not (tmp_path / "abc").exists()


def test_a_wide_chart_is_scaled_up_so_its_text_grows_with_it() -> None:
    spec = {**SPECS["line"], "width": 1200, "height": 675}
    svg, warnings = render(Chart.model_validate(spec))
    assert warnings == []
    assert svg.startswith('<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="675" viewBox="0 0 960 540"')
    _, drawn = _visual(render_chart(**spec))
    root, _ = sanitize(drawn)
    assert _size(root) == (960, 540) and (root.get("width"), root.get("height")) == ("1200", "675")
