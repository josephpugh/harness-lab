"""Presentation-quality charts, drawn as SVG from a data spec. Used by the `render_chart` tool (visuals.py).

The model chooses the form and writes the words; this module does the geometry, so axes, ticks, label
placement and spacing come out right every time. It follows the design rules in the data-visualization
skill (lab_mcp_server/skills/data-visualization): one validated categorical palette used in a fixed
order, thin marks with a rounded data end, hairline grids, selective direct labels instead of a number
on every point, text in ink colors only, and a title that states the takeaway.

Text can't be measured without a browser, so widths are estimated from Helvetica's metrics with a
margin for wider system fonts. Every layout decision that depends on text (axis gutters, label fitting,
legend wrapping) leaves room for that error.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Literal
from xml.sax.saxutils import escape

from pydantic import BaseModel, Field, model_validator

FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
PAD = 40  # Space around everything, in px.
# The type scale, for a 960px-wide chart. It's often shown smaller (the app shows it at about 780px), so
# labels are a little larger than the title and subtitle would suggest. Nothing a reader needs is under 11px.
TITLE, SUBTITLE, EYEBROW = 22.4, 13.6, 11.4
TICK, CATEGORY, LEGEND, VALUE, NOTE, SOURCE = 12.3, 12.8, 12.8, 13.2, 12.3, 11.4
SMALL = 11.4  # Value labels on crowded bars.
HERO, NAME, LABEL = 44.8, 14, 13.2  # Segmented total, segmented part names, KPI labels and deltas.
MINUS = "−"  # A real minus sign: the hyphen is too short next to figures.


# --- The spec ---------------------------------------------------------------------------------------


class Format(BaseModel):
    """How values are written. Percent values are given as shown: 12.5 means 12.5%."""

    unit: Literal["number", "currency", "percent"] = "number"
    currency: str = Field("$", description="Currency symbol, written before the value.")
    decimals: int | None = Field(None, ge=0, le=4, description="Fixed decimals. Default: chosen per value.")
    prefix: str = ""
    suffix: str = Field("", description="Written after the value, e.g. ' units' or ' hrs'.")


class Series(BaseModel):
    name: str
    values: list[float | None] = Field(description="One per category, in order. null leaves a gap in a line.")


class Point(BaseModel):
    x: float
    y: float
    label: str | None = Field(None, description="Only for the few points worth naming.")
    series: str | None = Field(None, description="Group name. At most 3 groups.")


class Step(BaseModel):
    label: str
    value: float | None = Field(None, description="Change for a step; level for a total (omit to use the running total).")
    total: bool = Field(False, description="True for a bar that shows the running level from zero: the start, subtotals, the end.")


class Tile(BaseModel):
    label: str
    value: float
    format: Format | None = None
    delta: float | None = Field(None, description="Change vs the comparison period. A percent change if delta_unit is 'percent'.")
    delta_unit: Literal["percent", "value"] = "percent"
    delta_label: str | None = Field(None, description="What the delta compares with, e.g. 'vs Q3'.")
    good: Literal["up", "down"] = Field("up", description="Which direction is good news, for the delta's color.")
    trend: list[float] | None = Field(None, description="Recent values, oldest first, for a sparkline. 6-24 points.")


class Annotation(BaseModel):
    text: str = Field(description="A short callout, at most about 8 words.")
    category: str | None = Field(None, description="The category (x label) it points at.")
    x: float | None = Field(None, description="For scatter: the point's x value.")
    series: str | None = Field(None, description="Which series' value it points at. Default: the first series.")


class ReferenceLine(BaseModel):
    value: float
    label: str | None = None


ChartType = Literal["column", "bar", "line", "area", "scatter", "waterfall", "segmented", "kpi"]


class Chart(BaseModel):
    type: ChartType = Field(
        description=(
            "column: compare a few categories or periods (vertical bars). bar: ranked comparison or long names "
            "(horizontal). line: trends over time. area: one or two trends, emphasizing volume. scatter: "
            "relationship between two measures. waterfall: how a total is built up or broken down. segmented: "
            "one whole split into at most 6 parts. kpi: one to six headline numbers as stat tiles."
        )
    )
    title: str = Field(description="The takeaway in a sentence, e.g. 'North overtook South in March'. Not a label like 'Sales by region'.")
    subtitle: str | None = Field(None, description="What is measured, units and period, e.g. 'Monthly revenue, USD, Jan-Jun 2026'.")
    eyebrow: str | None = Field(None, description="Optional small label above the title, e.g. 'Q2 review'.")
    source: str | None = Field(None, description="Data source or a note, shown at the bottom.")
    categories: list[str] | None = Field(None, description="x labels for column/line/area, rows for bar, wholes for segmented.")
    series: list[Series] | None = Field(None, description="For column, bar, line, area, segmented. Up to 8; 1-4 reads best.")
    points: list[Point] | None = Field(None, description="For scatter.")
    steps: list[Step] | None = Field(None, description="For waterfall, in order.")
    tiles: list[Tile] | None = Field(None, description="For kpi: 1-6 tiles.")
    format: Format = Field(default_factory=Format, description="How values (and the value axis) are written.")
    x_format: Format | None = Field(None, description="For scatter: how x values are written.")
    stacked: bool = Field(False, description="column/bar: stack series instead of grouping them.")
    sort: Literal["none", "desc", "asc"] = Field("none", description="bar/column: order by value. Keep 'none' for a natural order such as months.")
    highlight: str | None = Field(None, description="A category (single series) or series name to emphasize; the rest turn gray.")
    labels: Literal["auto", "all", "none"] = Field("auto", description="Value labels. auto labels what reads well.")
    curve: Literal["smooth", "linear"] = "smooth"
    markers: bool = Field(False, description="line/area: a dot on every point, for short series.")
    trendline: bool = Field(False, description="scatter: add a least-squares line.")
    annotations: list[Annotation] = Field(default_factory=list, description="At most 3 callouts on the data.")
    reference_lines: list[ReferenceLine] = Field(default_factory=list, description="Targets or thresholds on the value axis.")
    x_label: str | None = Field(None, description="Axis title, only when the subtitle doesn't make it clear.")
    y_label: str | None = None
    y_min: float | None = None
    y_max: float | None = None
    theme: Literal["light", "dark"] = "light"
    width: int = Field(960, ge=480, le=1600, description=(
        "Image width in px. Wider charts are laid out at 960px and scaled up, so the text grows with them."))
    height: int | None = Field(None, ge=240, le=1600, description="Default: 540 at 960px wide, or fitted to the content for bar, segmented and kpi.")

    @model_validator(mode="after")
    def _check(self) -> Chart:
        t = self.type
        needs = {"scatter": "points", "waterfall": "steps", "kpi": "tiles"}.get(t, "series")
        if not getattr(self, needs):
            raise ValueError(f"A {t} chart needs `{needs}`.")
        if needs == "series":
            assert self.series is not None
            if t != "segmented" or self.categories:
                count = len(self.categories or [])
                if not count:
                    raise ValueError(f"A {t} chart needs `categories`.")
                for s in self.series:
                    if len(s.values) != count:
                        raise ValueError(f"Series {s.name!r} has {len(s.values)} values for {count} categories.")
            if len(self.series) > 8:
                raise ValueError("At most 8 series: fold the smallest into 'Other', or split into several charts.")
        if t == "scatter" and len({p.series for p in self.points or []}) > 3:
            raise ValueError("A scatter plot takes at most 3 groups: more can't be told apart. Fold or split them.")
        if t == "kpi" and len(self.tiles or []) > 6:
            raise ValueError("At most 6 tiles.")
        return self


# --- Colors -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Theme:
    surface: str
    ink: str
    ink2: str
    grid: str
    axis: str
    muted: str  # De-emphasized marks.
    border: str
    series: tuple[str, ...]
    good: str  # Text for good news.
    bad: str
    total: str  # Waterfall totals.
    rise: str
    fall: str


LIGHT = Theme(
    surface="#ffffff", ink="#191919", ink2="#666666", grid="#e7e7e7", axis="#c2c2c2", muted="#d3d3d3",
    border="rgba(11,11,11,0.10)",
    series=("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"),
    good="#006c10", bad="#d03a3b", total="#0f4a96", rise="#519ced", fall="#ec4647",
)
DARK = Theme(
    surface="#191919", ink="#efefef", ink2="#9c9c9c", grid="#303030", axis="#474747", muted="#474747",
    border="rgba(255,255,255,0.10)",
    series=("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"),
    good="#53c556", bad="#eb6263", total="#84b9f3", rise="#338ced", fall="#eb6263",
)


def ink_on(fill: str) -> str:
    """White text on a fill, or near-black on a light one such as yellow."""
    if not fill.startswith("#") or len(fill) != 7:
        return "#ffffff"
    r, g, b = (int(fill[i : i + 2], 16) / 255 for i in (1, 3, 5))
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    luminance = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    return "#0b0b0b" if luminance > 0.42 else "#ffffff"


# --- Text -------------------------------------------------------------------------------------------

# Helvetica advance widths (per 1000 em) for printable ASCII, from space (32) to tilde (126).
_WIDTHS = [
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556,
    556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778,
    722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278,
    278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
]


def text_width(text: str, size: float, weight: int = 400) -> float:
    units = sum(_WIDTHS[ord(c) - 32] if 32 <= ord(c) <= 126 else 600 for c in text)
    # System UI fonts (SF Pro, Segoe UI) run a little wider than Helvetica, and bold more so.
    return units / 1000 * size * (1.06 if weight < 600 else 1.12)


def ellipsize(text: str, size: float, weight: int, width: float) -> str:
    if text_width(text, size, weight) <= width:
        return text
    while text and text_width(text + "…", size, weight) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(text: str, size: float, weight: int, width: float, max_lines: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if current and text_width(trial, size, weight) > width:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[: max_lines - 1] + [ellipsize(" ".join(lines[max_lines - 1 :]), size, weight, width)]
    return [ellipsize(line, size, weight, width) for line in lines] or [""]


# --- Numbers ----------------------------------------------------------------------------------------


def _strip(text: str) -> str:
    return text.rstrip("0").rstrip(".") if "." in text else text


def fmt(
    value: float, f: Format, *, compact: bool | None = None, signed: bool = False, decimals: int | None = None,
    trim: bool = False,
) -> str:
    """1,284 / 12.9K / $4.2M / 12.5% / −$350. Values of 10,000 or more are compacted unless told otherwise."""
    a = abs(value)
    if compact is None:
        compact = a >= 10_000
    body = ""
    if compact and a >= 1000:
        for div, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
            if a >= div * 0.9995:
                x = a / div
                d = decimals if decimals is not None else (1 if x < 1000 else 0)  # 341.8M, not 342M
                body = _strip(f"{x:.{d}f}") + suffix
                break
    if not body:
        if decimals is None:
            decimals = f.decimals
        if decimals is None:
            if float(a).is_integer() or a >= 100:
                decimals = 0
            elif f.unit == "currency":
                decimals = 2
            else:
                decimals = 1 if a >= 1 else 2
        body = f"{a:,.{decimals}f}"
        if trim:
            body = _strip(body)
    if f.unit == "currency":
        body = f.currency + body
    elif f.unit == "percent":
        body += "%"
    body = f.prefix + body + f.suffix
    rounded_zero = not any(ch in "123456789" for ch in body)
    sign = MINUS if value < 0 and not rounded_zero else ("+" if signed and value > 0 and not rounded_zero else "")
    return sign + body


def compact_labels(chart: Chart) -> bool:
    """One style for every value label in a chart: compact (95K) only when values reach 100,000."""
    values = [abs(v) for s in chart.series or [] for v in s.values if v is not None]
    values += [abs(s.value) for s in chart.steps or [] if s.value is not None]
    return max(values, default=0) >= 100_000


def nice_ticks(lo: float, hi: float, count: int = 5) -> list[float]:
    if hi == lo:
        hi = lo + (abs(lo) or 1)
    raw = (hi - lo) / max(count, 1)
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if raw / mag <= m)
    start = math.floor(lo / step + 1e-9) * step
    end = math.ceil(hi / step - 1e-9) * step
    return [round(start + i * step, 10) for i in range(round((end - start) / step) + 1)]


def tick_formatter(ticks: list[float], f: Format):
    """One style for the whole axis: in full below 10,000, compact (10K, 20K) on an axis that reaches it."""
    step = abs(ticks[1] - ticks[0]) if len(ticks) > 1 else 1
    compact = max(abs(t) for t in ticks) >= 10_000
    div = next(d for d in (1e12, 1e9, 1e6, 1e3, 1) if max(abs(t) for t in ticks) >= d) if compact else 1
    # Enough decimals to write the step exactly: a 2.5 step needs one (2.5, 5.0, 7.5), not 2, 5, 8.
    decimals = next((d for d in range(5) if abs(round(step / div, d) - step / div) < 1e-9), 4)
    return lambda v: fmt(v, f, compact=compact, decimals=decimals, trim=True)


def value_domain(values: list[float], *, zero: bool, y_min: float | None, y_max: float | None) -> tuple[list[float], float, float]:
    lo, hi = min(values), max(values)
    if zero:
        lo, hi = min(lo, 0), max(hi, 0)
    elif lo >= 0 and lo <= 0.4 * hi:
        lo = 0  # Close enough to zero that leaving it out would exaggerate the change.
    if y_min is not None:
        lo = y_min
    if y_max is not None:
        hi = y_max
    if not zero and lo != 0 and lo != y_min:
        pad = (hi - lo) * 0.08
        lo = lo - pad if lo - pad > 0 or lo < 0 else 0
    ticks = min(
        (nice_ticks(lo, hi, count) for count in (4, 5, 6)),
        key=lambda ts: ((ts[-1] - ts[0]) / ((hi - lo) or 1), abs(len(ts) - 6)),
    )
    if y_min is not None:
        ticks = [t for t in ticks if t >= y_min - 1e-9] or ticks
    if y_max is not None:
        ticks = [t for t in ticks if t <= y_max + 1e-9] or ticks
    return ticks, min(ticks[0], lo), max(ticks[-1], hi)


# --- Drawing ----------------------------------------------------------------------------------------


def n(v: float) -> str:
    return _strip(f"{v:.2f}")


def rrect(x: float, y: float, w: float, h: float, tl: float = 0, tr: float = 0, br: float = 0, bl: float = 0) -> str:
    """A rectangle path with its own radius per corner, so a bar can be rounded only at its data end."""
    if w < 0:
        x, w, tl, tr, br, bl = x + w, -w, tr, tl, bl, br
    if h < 0:
        y, h, tl, tr, br, bl = y + h, -h, bl, br, tr, tl
    cap = min(w, h) / 2
    tl, tr, br, bl = (min(r, cap) for r in (tl, tr, br, bl))
    return (
        f"M{n(x + tl)},{n(y)}H{n(x + w - tr)}A{n(tr)},{n(tr)} 0 0 1 {n(x + w)},{n(y + tr)}"
        f"V{n(y + h - br)}A{n(br)},{n(br)} 0 0 1 {n(x + w - br)},{n(y + h)}"
        f"H{n(x + bl)}A{n(bl)},{n(bl)} 0 0 1 {n(x)},{n(y + h - bl)}V{n(y + tl)}A{n(tl)},{n(tl)} 0 0 1 {n(x + tl)},{n(y)}Z"
    )


def line_path(points: list[tuple[float, float]], smooth: bool) -> str:
    """Straight segments, or a monotone cubic curve (no overshoot, so it never invents a peak or dip)."""
    if len(points) < 3 or not smooth:
        return "M" + "L".join(f"{n(x)},{n(y)}" for x, y in points)
    xs, ys = zip(*points, strict=True)
    dx = [xs[i + 1] - xs[i] for i in range(len(xs) - 1)]
    m = [(ys[i + 1] - ys[i]) / dx[i] if dx[i] else 0 for i in range(len(dx))]
    t = [m[0]]
    for i in range(1, len(m)):
        if m[i - 1] * m[i] <= 0:
            t.append(0.0)
        else:
            t.append(3 * (dx[i - 1] + dx[i]) / ((2 * dx[i] + dx[i - 1]) / m[i - 1] + (dx[i] + 2 * dx[i - 1]) / m[i]))
    t.append(m[-1])
    d = f"M{n(xs[0])},{n(ys[0])}"
    for i in range(len(dx)):
        h = dx[i] / 3
        d += f"C{n(xs[i] + h)},{n(ys[i] + t[i] * h)} {n(xs[i + 1] - h)},{n(ys[i + 1] - t[i + 1] * h)} {n(xs[i + 1])},{n(ys[i + 1])}"
    return d


@dataclass
class Canvas:
    width: int
    theme: Theme
    parts: list[str] = field(default_factory=list)
    defs: list[str] = field(default_factory=list)

    def add(self, markup: str) -> None:
        self.parts.append(markup)

    def text(
        self, x: float, y: float, s: str, *, size: float = SOURCE, fill: str | None = None, weight: int = 400,
        anchor: str = "start", tabular: bool = False, spacing: float | None = None,
    ) -> None:
        attrs = f'x="{n(x)}" y="{n(y)}" font-size="{n(size)}" fill="{fill or self.theme.ink}"'
        if weight != 400:
            attrs += f' font-weight="{weight}"'
        if anchor != "start":
            attrs += f' text-anchor="{anchor}"'
        if spacing:
            attrs += f' letter-spacing="{n(spacing)}"'
        if tabular:
            attrs += ' style="font-variant-numeric:tabular-nums"'
        self.add(f"<text {attrs}>{escape(s)}</text>")

    def line(self, x1: float, y1: float, x2: float, y2: float, stroke: str, width: float = 1, dash: str | None = None) -> None:
        extra = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<line x1="{n(x1)}" y1="{n(y1)}" x2="{n(x2)}" y2="{n(y2)}" stroke="{stroke}" stroke-width="{n(width)}"{extra}/>')

    def path(self, d: str, fill: str = "none", **attrs: str | float) -> None:
        extra = "".join(f' {k.replace("_", "-")}="{v if isinstance(v, str) else n(v)}"' for k, v in attrs.items())
        self.add(f'<path d="{d}" fill="{fill}"{extra}/>')

    def dot(self, x: float, y: float, color: str, r: float = 4.5) -> None:
        """A marker with a 2px ring in the surface color, so it stays clear where it crosses a line."""
        self.add(f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(r)}" fill="{color}" stroke="{self.theme.surface}" stroke-width="2"/>')

    def svg(self, height: float, title: str, desc: str) -> str:
        t = self.theme
        defs = f"<defs>{''.join(self.defs)}</defs>" if self.defs else ""
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{n(height)}" '
            f'viewBox="0 0 {self.width} {n(height)}" role="img" aria-labelledby="chart-title chart-desc" '
            f'font-family="{FONT}">'
            f'<title id="chart-title">{escape(title)}</title><desc id="chart-desc">{escape(desc)}</desc>{defs}'
            f'<rect width="100%" height="100%" fill="{t.surface}"/>' + "".join(self.parts) + "</svg>"
        )


@dataclass
class LegendItem:
    label: str
    color: str
    shape: Literal["square", "line"] = "square"


class Layout:
    """The chart's frame: header (eyebrow, title, subtitle, legend) at the top, source at the bottom."""

    def __init__(self, chart: Chart, canvas: Canvas) -> None:
        self.chart = chart
        self.c = canvas
        self.t = canvas.theme
        self.left = PAD
        self.right = chart.width - PAD
        self.warnings: list[str] = []

    def header(self, legend: list[LegendItem]) -> float:
        chart, c, t = self.chart, self.c, self.t
        width = self.right - self.left
        y = PAD - 6
        if chart.eyebrow:
            c.text(self.left, y + 10, chart.eyebrow.upper(), size=EYEBROW, weight=600, fill=t.ink2, spacing=1)
            y += 21
        for line in wrap(chart.title, TITLE, 600, width, 2):
            c.text(self.left, y + 22, line, size=TITLE, weight=600, fill=t.ink, spacing=-0.3)
            y += 29
        if chart.subtitle:
            y += 2
            for line in wrap(chart.subtitle, SUBTITLE, 400, width, 2):
                c.text(self.left, y + 14, line, size=SUBTITLE, fill=t.ink2)
                y += 19
        if legend:
            y += 13
            x = self.left
            for item in legend:
                label = ellipsize(item.label, LEGEND, 400, 260)
                w = (16 if item.shape == "line" else 11) + 5 + text_width(label, LEGEND)
                if x > self.left and x + w > self.right:
                    x = self.left
                    y += 21
                if item.shape == "line":
                    c.line(x, y + 7, x + 13, y + 7, item.color, 2.5)
                    c.add(f'<circle cx="{n(x + 6.5)}" cy="{n(y + 7)}" r="3" fill="{item.color}"/>')
                    tx = x + 18
                else:
                    c.path(rrect(x, y + 2, 10, 10, 2.5, 2.5, 2.5, 2.5), item.color)
                    tx = x + 15
                c.text(tx, y + 11.5, label, size=LEGEND, fill=t.ink2)
                x = tx + text_width(label, LEGEND) + 20
            y += 16
        return y + 18

    def footer_height(self) -> float:
        return 42 if self.chart.source else PAD - 8

    def footer(self, height: float) -> None:
        if self.chart.source:
            text = ellipsize(self.chart.source, SOURCE, 400, self.right - self.left)
            self.c.text(self.left, height - PAD + 12, text, size=SOURCE, fill=self.t.ink2)


# --- Shared pieces ----------------------------------------------------------------------------------


def series_colors(chart: Chart, names: list[str], t: Theme) -> dict[str, str]:
    """Color follows the series, in palette order. With `highlight`, only that series keeps its color."""
    colors = {name: t.series[i % len(t.series)] for i, name in enumerate(names)}
    if chart.highlight and chart.highlight in colors:
        colors = {name: (color if name == chart.highlight else t.muted) for name, color in colors.items()}
    return colors


def place_x_labels(
    lay: Layout, centers: list[float], labels: list[str], y: float, band: float, *, ends_inside: tuple[float, float] | None = None
) -> float:
    """Category labels under an axis. Wraps to two lines, then shows every k-th, rather than rotating them.

    Returns the height used.
    """
    c, t = lay.c, lay.t
    widths = [text_width(s, CATEGORY) for s in labels]
    if max(widths, default=0) <= band - 8:
        rows = [[s] for s in labels]
        step = 1
    else:
        rows = [wrap(s, CATEGORY, 400, band - 8, 2) for s in labels]
        fits = all(text_width(line, CATEGORY) <= band - 8 for lines in rows for line in lines)
        no_ellipsis = all("…" not in "".join(lines) for lines in rows)
        if fits and no_ellipsis:
            step = 1
        else:
            rows = [[s] for s in labels]
            step = max(1, math.ceil((max(widths) + 16) / band))
            if step > 1:
                lay.warnings.append(f"Only every {step}th x label fits; the rest are left out.")
    last = len(labels) - 1
    for i, lines in enumerate(rows):
        if (last - i) % step:
            continue
        x = centers[i]
        anchor = "middle"
        if ends_inside:
            lo, hi = ends_inside
            half = max(text_width(s, CATEGORY) for s in lines) / 2
            if x - half < lo:
                anchor, x = "start", max(x - 4, lo)
            elif x + half > hi:
                anchor, x = "end", min(x + 4, hi)
        for k, line in enumerate(lines):
            c.text(x, y + 18 + k * 15, line, size=CATEGORY, fill=t.ink2, anchor=anchor)
    return 18 + 15 * max(len(lines) for lines in rows) - 6 if rows else 0


def y_gutter(ticks: list[float], f: Format) -> tuple[float, object]:
    label = tick_formatter(ticks, f)
    return max(text_width(label(v), TICK) for v in ticks) + 12, label


def draw_value_grid(lay: Layout, ticks: list[float], scale, x0: float, x1: float, label, *, labels: bool = True) -> None:
    c, t = lay.c, lay.t
    for v in ticks:
        y = scale(v)
        c.line(x0, y, x1, y, t.axis if v == 0 else t.grid, 1)
        if labels:
            c.text(x0 - 10, y + 4, label(v), size=TICK, fill=t.ink2, anchor="end", tabular=True)


def draw_y_title(lay: Layout, x: float, y: float) -> None:
    if lay.chart.y_label:
        lay.c.text(x, y, lay.chart.y_label, size=TICK, fill=lay.t.ink2)


def draw_reference_lines(lay: Layout, scale, x0: float, x1: float, *, vertical: bool = False, y0: float = 0, y1: float = 0) -> None:
    c, t, f = lay.c, lay.t, lay.chart.format
    for ref in lay.chart.reference_lines:
        text = f"{ref.label} {fmt(ref.value, f)}" if ref.label else fmt(ref.value, f)
        if vertical:
            x = scale(ref.value)
            c.line(x, y0, x, y1, t.ink2, 1, "4 4")
            c.text(x + 6, y0 + 11, text, size=NOTE, fill=t.ink2)
        else:
            y = scale(ref.value)
            c.line(x0, y, x1, y, t.ink2, 1, "4 4")
            c.text(x1, y - 7, text, size=NOTE, fill=t.ink2, anchor="end", weight=500)


def callout(lay: Layout, x: float, y: float, text: str, bounds: tuple[float, float, float, float]) -> None:
    """A callout: a short leader from the point to a note above it (or below, near the top)."""
    c, t = lay.c, lay.t
    x0, y0, x1, _ = bounds
    lines = wrap(text, NOTE, 500, 190, 2)
    w = max(text_width(s, NOTE, 500) for s in lines)
    above = y - 34 - 15 * len(lines) > y0 - 10
    tx = min(max(x, x0 + w / 2), x1 - w / 2)
    if above:
        c.line(x, y - 8, x, y - 28, t.ink2, 1)
        base = y - 34 - 15 * (len(lines) - 1)
    else:
        c.line(x, y + 8, x, y + 28, t.ink2, 1)
        base = y + 42
    for k, line in enumerate(lines):
        c.text(tx, base + 15 * k, line, size=NOTE, weight=500, fill=t.ink, anchor="middle")


def spread(desired: list[float], gap: float, lo: float, hi: float) -> list[float]:
    """Move labels apart so none are closer than `gap`, keeping them as near their marks as possible."""
    order = sorted(range(len(desired)), key=lambda i: desired[i])
    pos = [desired[i] for i in order]
    for _ in range(50):
        moved = False
        for i in range(1, len(pos)):
            if pos[i] - pos[i - 1] < gap:
                mid = (pos[i] + pos[i - 1]) / 2
                pos[i - 1], pos[i] = mid - gap / 2, mid + gap / 2
                moved = True
        if pos and pos[0] < lo:
            shift = lo - pos[0]
            pos = [p + shift for p in pos]
        if pos and pos[-1] > hi:
            shift = pos[-1] - hi
            pos = [p - shift for p in pos]
        if not moved:
            break
    out = [0.0] * len(desired)
    for k, i in enumerate(order):
        out[i] = pos[k]
    return out


def _sorted_categories(chart: Chart) -> tuple[list[str], list[Series]]:
    cats = list(chart.categories or [])
    series = list(chart.series or [])
    if chart.sort == "none" or not cats:
        return cats, series
    totals = [sum(v or 0 for v in values) for values in zip(*(s.values for s in series), strict=True)]
    order = sorted(range(len(cats)), key=lambda i: totals[i], reverse=chart.sort == "desc")
    return [cats[i] for i in order], [Series(name=s.name, values=[s.values[i] for i in order]) for s in series]


def _describe(chart: Chart) -> str:
    parts = [chart.subtitle or ""]
    if chart.series and chart.categories:
        for s in chart.series[:8]:
            pairs = ", ".join(f"{c}: {fmt(v, chart.format, compact=compact_labels(chart))}" for c, v in zip(chart.categories, s.values, strict=True) if v is not None)
            parts.append(f"{s.name}: {pairs}.")
    return " ".join(p for p in parts if p)[:2000]


# --- Column and bar ---------------------------------------------------------------------------------


def _bar_labels(chart: Chart, series_count: int, count: int) -> bool:
    if chart.labels != "auto":
        return chart.labels == "all"
    return (series_count == 1 or chart.stacked) and count <= 16


def column(chart: Chart) -> tuple[str, list[str]]:
    t = LIGHT if chart.theme == "light" else DARK
    c = Canvas(chart.width, t)
    lay = Layout(chart, c)
    cats, series = _sorted_categories(chart)
    names = [s.name for s in series]
    colors = series_colors(chart, names, t)
    single = len(series) == 1
    legend = [] if single else [LegendItem(nm, colors[nm] if colors[nm] != t.muted else t.muted) for nm in names]
    top = lay.header(legend)
    height = chart.height or 540
    bottom = height - lay.footer_height()

    stacked = chart.stacked and not single
    if stacked:
        pos = [sum(max(v or 0, 0) for v in col) for col in zip(*(s.values for s in series), strict=True)]
        neg = [sum(min(v or 0, 0) for v in col) for col in zip(*(s.values for s in series), strict=True)]
        values = pos + neg
    else:
        values = [v for s in series for v in s.values if v is not None]
    ticks, lo, hi = value_domain(values or [0], zero=True, y_min=chart.y_min, y_max=chart.y_max)
    labelled = _bar_labels(chart, len(series), len(cats))
    show_axis = not labelled or bool(chart.reference_lines)
    if not show_axis and chart.y_max is None:
        lo, hi = min(min(values or [0]), 0), max(max(values or [0]), 0) or 1
    gutter, tick_label = y_gutter(ticks, chart.format)
    x0 = lay.left + (gutter if show_axis else 0)
    x1 = lay.right
    plot_top = top + (21 if chart.y_label else 0) + (21 if labelled else 8)
    band = (x1 - x0) / len(cats)
    # The category labels' height depends on wrapping, so measure them before fixing the baseline.
    probe = Layout(chart, Canvas(chart.width, t))
    label_h = place_x_labels(probe, [x0 + band * (i + 0.5) for i in range(len(cats))], cats, 0, band)
    plot_bottom = bottom - label_h - 6
    if plot_bottom - plot_top < 120:
        lay.warnings.append("The chart is short for its content; consider a larger height.")
    scale = lambda v: plot_bottom - (v - lo) / (hi - lo) * (plot_bottom - plot_top)

    if chart.y_label:
        draw_y_title(lay, lay.left, top + 10)
    if show_axis:
        draw_value_grid(lay, ticks, scale, x0, x1, tick_label)
    else:
        c.line(x0, scale(0), x1, scale(0), t.axis, 1)

    k = 1 if stacked else len(series)
    group = band * (0.62 if k == 1 else 0.78)
    bar_w = min(56.0 if k == 1 else 44.0, (group - 2 * (k - 1)) / k)
    group = bar_w * k + 2 * (k - 1)
    radius = min(6.0, bar_w / 4 + 1)
    for i, _cat in enumerate(cats):
        gx = x0 + band * i + (band - group) / 2
        if stacked:
            up = down = 0.0
            nonzero = [j for j, s in enumerate(series) if s.values[i]]
            last_up = max((j for j in nonzero if (series[j].values[i] or 0) > 0), default=None)
            last_down = max((j for j in nonzero if (series[j].values[i] or 0) < 0), default=None)
            for j, s in enumerate(series):
                v = s.values[i] or 0
                if not v:
                    continue
                start = up if v > 0 else down
                end = start + v
                ya, yb = scale(start), scale(end)
                end_cap = j == (last_up if v > 0 else last_down)
                # A 2px surface gap between segments: each one stops short of the next.
                gap = 0 if end_cap else 2
                if v > 0:
                    yb += gap
                    d = rrect(gx, yb, bar_w, ya - yb, radius if end_cap else 0, radius if end_cap else 0, 0, 0)
                    up = end
                else:
                    yb -= gap
                    d = rrect(gx, ya, bar_w, yb - ya, 0, 0, radius if end_cap else 0, radius if end_cap else 0)
                    down = end
                c.path(d, colors[s.name])
            if labelled:
                total = sum(v or 0 for v in (s.values[i] for s in series))
                y = scale(up) - 7 if total >= 0 else scale(down) + 16
                c.text(gx + bar_w / 2, y, fmt(total, chart.format, compact=compact_labels(chart)), size=VALUE, weight=600, anchor="middle", tabular=True)
        else:
            for j, s in enumerate(series):
                v = s.values[i]
                if v is None:
                    continue
                bx = gx + j * (bar_w + 2)
                y0, yv = scale(0), scale(v)
                if v >= 0:
                    d = rrect(bx, yv, bar_w, y0 - yv, radius, radius, 0, 0)
                else:
                    d = rrect(bx, y0, bar_w, yv - y0, 0, 0, radius, radius)
                color = colors[s.name]
                if single and chart.highlight:
                    color = t.series[0] if _cat == chart.highlight else t.muted
                if abs(yv - y0) >= 0.5:
                    c.path(d, color)
                if labelled:
                    emphasis = not chart.highlight or _cat == chart.highlight or (not single and s.name == chart.highlight)
                    y = yv - 7 if v >= 0 else yv + 16
                    c.text(
                        bx + bar_w / 2, y, fmt(v, chart.format, compact=compact_labels(chart)), size=VALUE if k <= 2 else SMALL,
                        weight=600 if emphasis else 400, fill=t.ink if emphasis else t.ink2, anchor="middle", tabular=True,
                    )
    draw_reference_lines(lay, scale, x0, x1)
    place_x_labels(lay, [x0 + band * (i + 0.5) for i in range(len(cats))], cats, plot_bottom, band)
    _annotate_categories(lay, cats, series, lambda i: x0 + band * (i + 0.5), scale, (x0, plot_top, x1, plot_bottom), stacked)
    lay.footer(height)
    return c.svg(height, chart.title, _describe(chart)), lay.warnings


def bar(chart: Chart) -> tuple[str, list[str]]:
    t = LIGHT if chart.theme == "light" else DARK
    c = Canvas(chart.width, t)
    lay = Layout(chart, c)
    cats, series = _sorted_categories(chart)
    names = [s.name for s in series]
    colors = series_colors(chart, names, t)
    single = len(series) == 1
    stacked = chart.stacked and not single
    legend = [] if single else [LegendItem(nm, colors[nm]) for nm in names]
    top = lay.header(legend)

    k = 1 if stacked else len(series)
    bar_h = 24.0 if k == 1 else max(12.0, min(20.0, 44.0 / k))
    row = max(44.0, k * (bar_h + 2) + 18)
    labelled = _bar_labels(chart, len(series), len(cats))
    show_axis = not labelled or bool(chart.reference_lines)
    axis_h = 27 if show_axis else 0
    plot_top = top + (20 if chart.y_label else 0)
    height = chart.height or math.ceil(plot_top + row * len(cats) + axis_h + lay.footer_height())
    plot_bottom = height - lay.footer_height() - axis_h
    row = (plot_bottom - plot_top) / len(cats)
    bar_h = min(bar_h, row * 0.62 / k * (1 if k == 1 else 1.2))

    if stacked:
        pos = [sum(max(v or 0, 0) for v in col) for col in zip(*(s.values for s in series), strict=True)]
        neg = [sum(min(v or 0, 0) for v in col) for col in zip(*(s.values for s in series), strict=True)]
        values = pos + neg
    else:
        values = [v for s in series for v in s.values if v is not None]
    ticks, lo, hi = value_domain(values or [0], zero=True, y_min=chart.y_min, y_max=chart.y_max)
    if not show_axis and chart.y_max is None:
        lo, hi = min(min(values or [0]), 0), max(max(values or [0]), 0) or 1

    label_w = min(max(text_width(s, CATEGORY + 0.5) for s in cats) + 4, (lay.right - lay.left) * 0.34)
    x0 = lay.left + label_w + 14
    # Room for the value labels at the bar ends.
    end_room = max(text_width(fmt(v, chart.format, compact=compact_labels(chart)), VALUE, 600) for v in values) + 12 if labelled else 8
    neg_room = end_room if lo < 0 and labelled else 0
    x1 = lay.right - (end_room if hi > 0 else 0)
    xs = lambda v: (x0 + neg_room) + (v - lo) / (hi - lo) * (x1 - x0 - neg_room)

    if chart.y_label:
        draw_y_title(lay, lay.left, top + 10)
    if show_axis:
        label = tick_formatter(ticks, chart.format)
        for v in ticks:
            x = xs(v)
            c.line(x, plot_top, x, plot_bottom, t.axis if v == 0 else t.grid, 1)
            c.text(x, plot_bottom + 18, label(v), size=TICK, fill=t.ink2, anchor="middle", tabular=True)
    else:
        c.line(xs(0), plot_top + 4, xs(0), plot_bottom - 4, t.axis, 1)

    radius = min(6.0, bar_h / 4 + 1)
    for i, cat in enumerate(cats):
        cy = plot_top + row * (i + 0.5)
        emphasis = not chart.highlight or cat == chart.highlight
        c.text(x0 - 14, cy + 4.5, ellipsize(cat, CATEGORY + 0.5, 400, label_w), size=CATEGORY + 0.5, fill=t.ink if emphasis else t.ink2, anchor="end",
               weight=600 if chart.highlight and cat == chart.highlight else 400)
        group = bar_h * k + 2 * (k - 1)
        gy = cy - group / 2
        if stacked:
            right = left = 0.0
            nonzero = [j for j, s in enumerate(series) if s.values[i]]
            last_pos = max((j for j in nonzero if (series[j].values[i] or 0) > 0), default=None)
            for j, s in enumerate(series):
                v = s.values[i] or 0
                if not v:
                    continue
                start = right if v > 0 else left
                end_cap = j == last_pos if v > 0 else False
                xa, xb = xs(start), xs(start + v)
                gap = 0 if end_cap else 2
                if v > 0:
                    c.path(rrect(xa, gy, xb - xa - gap, bar_h, 0, radius if end_cap else 0, radius if end_cap else 0, 0), colors[s.name])
                    right += v
                else:
                    c.path(rrect(xb + gap, gy, xa - xb - gap, bar_h), colors[s.name])
                    left += v
            if labelled:
                total = sum(s.values[i] or 0 for s in series)
                c.text(xs(right) + 8, cy + 4.5, fmt(total, chart.format, compact=compact_labels(chart)), size=VALUE, weight=600, tabular=True)
        else:
            for j, s in enumerate(series):
                v = s.values[i]
                if v is None:
                    continue
                by = gy + j * (bar_h + 2)
                xa, xb = xs(0), xs(v)
                color = colors[s.name]
                if single and chart.highlight:
                    color = t.series[0] if emphasis else t.muted
                if v >= 0:
                    c.path(rrect(xa, by, xb - xa, bar_h, 0, radius, radius, 0), color)
                else:
                    c.path(rrect(xb, by, xa - xb, bar_h, radius, 0, 0, radius), color)
                if labelled:
                    strong = emphasis or (not single and s.name == chart.highlight)
                    text = fmt(v, chart.format, compact=compact_labels(chart))
                    size = VALUE if k <= 2 else SMALL
                    if v >= 0:
                        c.text(xb + 8, by + bar_h / 2 + size * 0.36, text, size=size, weight=600 if strong else 400,
                               fill=t.ink if strong else t.ink2, tabular=True)
                    else:
                        c.text(xb - 8, by + bar_h / 2 + size * 0.36, text, size=size, weight=600 if strong else 400,
                               fill=t.ink if strong else t.ink2, anchor="end", tabular=True)
    draw_reference_lines(lay, xs, 0, 0, vertical=True, y0=plot_top, y1=plot_bottom)
    lay.footer(height)
    return c.svg(height, chart.title, _describe(chart)), lay.warnings


def _annotate_categories(lay: Layout, cats: list[str], series: list[Series], x_of, scale, bounds, stacked: bool) -> None:
    for note in lay.chart.annotations[:3]:
        if note.category not in cats:
            lay.warnings.append(f"Annotation {note.text!r} names a category that isn't in the chart.")
            continue
        i = cats.index(note.category)
        target = next((s for s in series if s.name == note.series), series[0])
        v = sum(s.values[i] or 0 for s in series) if stacked else target.values[i]
        if v is None:
            continue
        callout(lay, x_of(i), scale(v), note.text, bounds)


# --- Line and area ----------------------------------------------------------------------------------


def line(chart: Chart) -> tuple[str, list[str]]:
    t = LIGHT if chart.theme == "light" else DARK
    c = Canvas(chart.width, t)
    lay = Layout(chart, c)
    cats = list(chart.categories or [])
    series = list(chart.series or [])
    names = [s.name for s in series]
    colors = series_colors(chart, names, t)
    single = len(series) == 1
    area = chart.type == "area"
    legend = [] if single else [LegendItem(nm, colors[nm], "line") for nm in names]
    top = lay.header(legend)
    height = chart.height or 540
    bottom = height - lay.footer_height()

    values = [v for s in series for v in s.values if v is not None] + [r.value for r in chart.reference_lines]
    ticks, lo, hi = value_domain(values or [0], zero=area, y_min=chart.y_min, y_max=chart.y_max)
    gutter, tick_label = y_gutter(ticks, chart.format)
    x0 = lay.left + gutter

    # End labels: the value (and, for several series, the name) where each line ends.
    ends = []
    for s in series:
        last = max((i for i, v in enumerate(s.values) if v is not None), default=None)
        if last is None:
            continue
        value = fmt(s.values[last], chart.format, compact=compact_labels(chart))  # type: ignore[arg-type]
        ends.append((s, last, value))
    label_room = max(
        (text_width(v, VALUE, 600) + (0 if single else text_width(s.name, VALUE) + 8) for s, _, v in ends), default=0
    )
    end_labels = chart.labels != "none" and label_room < (lay.right - x0) * 0.32
    x1 = lay.right - (label_room + 20 if end_labels else 8)
    plot_top = top + (21 if chart.y_label else 0) + 8
    count = len(cats)
    step = (x1 - x0) / max(count - 1, 1)
    xs = [x0 + step * i if count > 1 else (x0 + x1) / 2 for i in range(count)]
    probe = Layout(chart, Canvas(chart.width, t))
    label_h = place_x_labels(probe, xs, cats, 0, step if count > 1 else x1 - x0, ends_inside=(lay.left, lay.right))
    plot_bottom = bottom - label_h - 4
    scale = lambda v: plot_bottom - (v - lo) / (hi - lo) * (plot_bottom - plot_top)

    if chart.y_label:
        draw_y_title(lay, lay.left, top + 10)
    draw_value_grid(lay, ticks, scale, x0, x1 + (12 if end_labels else 0), tick_label)
    draw_reference_lines(lay, scale, x0, x1)

    # Gray series first, so the highlighted one is drawn on top.
    order = sorted(range(len(series)), key=lambda i: colors[series[i].name] != t.muted)
    for idx in order:
        s = series[idx]
        color = colors[s.name]
        runs: list[list[tuple[float, float]]] = [[]]
        for i, v in enumerate(s.values):
            if v is None:
                runs.append([])
            else:
                runs[-1].append((xs[i], scale(v)))
        runs = [r for r in runs if r]
        if area:
            gid = f"fill-{idx}"
            top_opacity = 0.22 if len(series) == 1 else 0.14
            c.defs.append(
                f'<linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1">'
                f'<stop offset="0" stop-color="{color}" stop-opacity="{top_opacity}"/>'
                f'<stop offset="1" stop-color="{color}" stop-opacity="0.02"/></linearGradient>'
            )
            base = scale(max(lo, 0))
            for run in runs:
                d = line_path(run, chart.curve == "smooth") + f"L{n(run[-1][0])},{n(base)}L{n(run[0][0])},{n(base)}Z"
                c.path(d, f"url(#{gid})")
        emphasized = color != t.muted
        width = 3 if (chart.highlight == s.name or single) else 2.25 if emphasized else 2
        for run in runs:
            c.path(line_path(run, chart.curve == "smooth"), "none", stroke=color, stroke_width=width,
                   stroke_linejoin="round", stroke_linecap="round")
        if chart.markers and len(cats) <= 24:
            for x, y in (p for run in runs for p in run):
                c.dot(x, y, color, 3.5)

    if end_labels and ends:
        desired = [scale(s.values[last]) for s, last, _ in ends]  # type: ignore[arg-type]
        placed = spread(desired, 18, plot_top, plot_bottom)
        for (s, last, value), want, got in zip(ends, desired, placed, strict=True):
            color = colors[s.name]
            x = xs[last]
            c.dot(x, want, color, 5 if single else 4.5)
            lx = x1 + 12
            if abs(want - got) > 2:
                c.path(f"M{n(x + 6)},{n(want)}L{n(lx - 6)},{n(got)}", "none", stroke=t.axis, stroke_width=1)
            emphasis = color != t.muted
            c.text(lx, got + 4, value, size=VALUE, weight=600, fill=t.ink if emphasis else t.ink2, tabular=True)
            if not single:
                c.text(lx + text_width(value, VALUE, 600) + 6, got + 4, s.name, size=VALUE, fill=t.ink2)
    else:
        for s, last, _ in ends:
            c.dot(xs[last], scale(s.values[last]), colors[s.name])  # type: ignore[arg-type]

    place_x_labels(lay, xs, cats, plot_bottom, step if count > 1 else x1 - x0, ends_inside=(lay.left, lay.right))
    _annotate_categories(lay, cats, series, lambda i: xs[i], scale, (x0, plot_top, x1, plot_bottom), False)
    for note in chart.annotations[:3]:
        if note.category in cats:
            i = cats.index(note.category)
            s = next((s for s in series if s.name == note.series), series[0])
            if s.values[i] is not None:
                c.dot(xs[i], scale(s.values[i]), colors[s.name] if colors[s.name] != t.muted else t.ink2, 5)
    lay.footer(height)
    return c.svg(height, chart.title, _describe(chart)), lay.warnings


# --- Scatter ----------------------------------------------------------------------------------------


def scatter(chart: Chart) -> tuple[str, list[str]]:
    t = LIGHT if chart.theme == "light" else DARK
    c = Canvas(chart.width, t)
    lay = Layout(chart, c)
    points = chart.points or []
    groups = list(dict.fromkeys(p.series or "" for p in points))
    colors = series_colors(chart, groups, t)
    legend = [LegendItem(g, colors[g]) for g in groups] if len(groups) > 1 else []
    top = lay.header(legend)
    height = chart.height or 540
    bottom = height - lay.footer_height()

    xf = chart.x_format or Format()
    xticks, xlo, xhi = value_domain([p.x for p in points], zero=False, y_min=None, y_max=None)
    yticks, ylo, yhi = value_domain([p.y for p in points], zero=False, y_min=chart.y_min, y_max=chart.y_max)
    gutter, ylabel = y_gutter(yticks, chart.format)
    xlabel = tick_formatter(xticks, xf)
    x0, x1 = lay.left + gutter, lay.right - 8
    plot_top = top + (21 if chart.y_label else 0) + 8
    plot_bottom = bottom - 24 - (21 if chart.x_label else 0)
    sx = lambda v: x0 + (v - xlo) / (xhi - xlo) * (x1 - x0)
    sy = lambda v: plot_bottom - (v - ylo) / (yhi - ylo) * (plot_bottom - plot_top)

    if chart.y_label:
        draw_y_title(lay, lay.left, top + 10)
    draw_value_grid(lay, yticks, sy, x0, x1, ylabel)
    for v in xticks:
        x = sx(v)
        c.line(x, plot_top, x, plot_bottom, t.grid, 1)
        c.text(x, plot_bottom + 18, xlabel(v), size=TICK, fill=t.ink2, anchor="middle", tabular=True)
    if chart.x_label:
        c.text((x0 + x1) / 2, plot_bottom + 39, chart.x_label, size=TICK, fill=t.ink2, anchor="middle")
    draw_reference_lines(lay, sy, x0, x1)

    if chart.trendline and len(points) > 2:
        mx = sum(p.x for p in points) / len(points)
        my = sum(p.y for p in points) / len(points)
        sxx = sum((p.x - mx) ** 2 for p in points)
        if sxx:
            slope = sum((p.x - mx) * (p.y - my) for p in points) / sxx
            a, b = xlo, xhi
            ya, yb = my + slope * (a - mx), my + slope * (b - mx)
            c.line(sx(a), sy(ya), sx(b), sy(yb), t.ink2, 1.5, "6 5")
    order = sorted(points, key=lambda p: colors[p.series or ""] != t.muted)
    for p in order:
        color = colors[p.series or ""]
        c.add(f'<circle cx="{n(sx(p.x))}" cy="{n(sy(p.y))}" r="5.5" fill="{color}" fill-opacity="0.9" '
              f'stroke="{t.surface}" stroke-width="1.5"/>')
    for p in points:
        if p.label:
            x, y = sx(p.x), sy(p.y)
            w = text_width(p.label, NOTE, 500)
            if x + 10 + w > x1:
                c.text(x - 10, y + 4, p.label, size=NOTE, weight=500, anchor="end")
            else:
                c.text(x + 10, y + 4, p.label, size=NOTE, weight=500)
    for note in chart.annotations[:3]:
        match = next((p for p in points if note.x is not None and abs(p.x - note.x) < 1e-9), None)
        if match:
            callout(lay, sx(match.x), sy(match.y), note.text, (x0, plot_top, x1, plot_bottom))
    lay.footer(height)
    return c.svg(height, chart.title, chart.subtitle or ""), lay.warnings


# --- Waterfall --------------------------------------------------------------------------------------


def waterfall(chart: Chart) -> tuple[str, list[str]]:
    t = LIGHT if chart.theme == "light" else DARK
    c = Canvas(chart.width, t)
    lay = Layout(chart, c)
    steps = chart.steps or []
    bars: list[tuple[str, float, float, str]] = []  # label, start, end, kind
    level = 0.0
    for s in steps:
        if s.total:
            end = s.value if s.value is not None else level
            bars.append((s.label, 0.0, end, "total"))
            level = end
        else:
            v = s.value or 0.0
            bars.append((s.label, level, level + v, "rise" if v > 0 else "fall" if v < 0 else "zero"))
            level += v
    kinds = {kind for *_, kind in bars}
    fill = {"total": t.total, "rise": t.rise, "fall": t.fall, "zero": t.axis}
    names = {"total": "Total", "rise": "Increase", "fall": "Decrease"}
    legend = [LegendItem(names[k], fill[k]) for k in ("total", "rise", "fall") if k in kinds]
    top = lay.header(legend if len(kinds) > 1 else [])
    height = chart.height or 540
    bottom = height - lay.footer_height()

    values = [v for _, a, b, _ in bars for v in (a, b)]
    _, lo, hi = value_domain(values, zero=True, y_min=chart.y_min, y_max=chart.y_max)
    x0, x1 = lay.left, lay.right
    band = (x1 - x0) / len(bars)
    cats = [label for label, *_ in bars]
    probe = Layout(chart, Canvas(chart.width, t))
    label_h = place_x_labels(probe, [x0 + band * (i + 0.5) for i in range(len(bars))], cats, 0, band)
    plot_top = top + 23
    plot_bottom = bottom - label_h - 6
    scale = lambda v: plot_bottom - (v - lo) / (hi - lo) * (plot_bottom - plot_top)
    c.line(x0, scale(0), x1, scale(0), t.axis, 1)
    bar_w = min(56.0, band * 0.62)
    r = 4.0
    for i, (_label, a, b, kind) in enumerate(bars):
        bx = x0 + band * i + (band - bar_w) / 2
        ya, yb = scale(a), scale(b)
        if kind == "total":
            d = rrect(bx, min(ya, yb), bar_w, abs(ya - yb), *((r, r, 0, 0) if b >= 0 else (0, 0, r, r)))
        else:
            d = rrect(bx, min(ya, yb), bar_w, max(abs(ya - yb), 1.5), r, r, r, r)
        c.path(d, fill[kind])
        if i + 1 < len(bars):
            nx = x0 + band * (i + 1) + (band - bar_w) / 2
            c.line(bx + bar_w, yb, nx, yb, t.axis, 1)
        value = b - a
        text = fmt(value, chart.format, signed=kind != "total", compact=compact_labels(chart))
        y = min(ya, yb) - 7 if (kind == "total" and b >= 0) or kind in ("rise", "zero") else max(ya, yb) + 16
        c.text(bx + bar_w / 2, y, text, size=VALUE, weight=600 if kind == "total" else 500,
               fill=t.ink, anchor="middle", tabular=True)
    place_x_labels(lay, [x0 + band * (i + 0.5) for i in range(len(bars))], cats, plot_bottom, band)
    lay.footer(height)
    desc = "; ".join(f"{label}: {fmt(b - a, chart.format, signed=kind != 'total')}" for label, a, b, kind in bars)
    return c.svg(height, chart.title, desc), lay.warnings


# --- Segmented (part to whole) ----------------------------------------------------------------------


def segmented(chart: Chart) -> tuple[str, list[str]]:
    t = LIGHT if chart.theme == "light" else DARK
    c = Canvas(chart.width, t)
    lay = Layout(chart, c)
    series = list(chart.series or [])
    cats = list(chart.categories or [])
    if len(series) == 1 and len(cats) > 1:
        # One whole, given as categories (the parts) and one series of amounts.
        series = [Series(name=cat, values=[v]) for cat, v in zip(cats, series[0].values, strict=True)]
        cats = []
    wholes = cats or [""]
    if len(series) > 6 and len(wholes) == 1:
        ranked = sorted(series, key=lambda s: s.values[0] or 0, reverse=True)
        other = sum(s.values[0] or 0 for s in ranked[5:])
        series = ranked[:5] + [Series(name="Other", values=[other])]
        lay.warnings.append("More than 6 parts: the smallest were folded into 'Other'.")
    names = [s.name for s in series]
    colors = series_colors(chart, names, t)

    if len(wholes) == 1:
        top = lay.header([])
        amounts = [max(s.values[0] or 0, 0) for s in series]
        total = sum(amounts) or 1
        hero = fmt(sum(amounts), chart.format, compact=compact_labels(chart))
        cols = 3 if len(series) > 4 else max(len(series), 1) if len(series) <= 3 else 2
        rows = math.ceil(len(series) / cols)
        height = chart.height or math.ceil(top + 136 + rows * 48 + lay.footer_height())
        y = top + 4
        c.text(lay.left, y + 40, hero, size=HERO, weight=600, spacing=-1)
        c.text(lay.left + text_width(hero, HERO, 600) - 2 + 10, y + 40, chart.y_label or "total", size=SUBTITLE, fill=t.ink2)
        y += 64
        bar_h = 40.0
        x = lay.left
        width = lay.right - lay.left - 2 * (len(series) - 1)
        for i, (s, amount) in enumerate(zip(series, amounts, strict=True)):
            w = amount / total * width
            if w <= 0:
                continue
            c.path(rrect(x, y, w, bar_h, 6, 6, 6, 6), colors[s.name])
            share = f"{amount / total * 100:.0f}%"
            if text_width(share, VALUE - 1, 600) + 20 <= w:
                c.text(x + 10, y + bar_h / 2 + 4, share, size=VALUE - 1, weight=600, fill=ink_on(colors[s.name]), tabular=True)
            x += w + 2
            _ = i
        y += bar_h + 26
        col_w = (lay.right - lay.left) / cols
        for i, (s, amount) in enumerate(zip(series, amounts, strict=True)):
            cx = lay.left + col_w * (i % cols)
            cy = y + 48 * (i // cols)
            c.path(rrect(cx, cy + 1.5, 10, 10, 2.5, 2.5, 2.5, 2.5), colors[s.name])
            c.text(cx + 16, cy + 11, ellipsize(s.name, NAME, 500, col_w - 26), size=NAME, weight=500)
            detail = f"{fmt(amount, chart.format, compact=compact_labels(chart))}  ·  {amount / total * 100:.1f}%"
            c.text(cx + 16, cy + 30, detail, size=LEGEND, fill=t.ink2, tabular=True)
        lay.footer(height)
        desc = "; ".join(f"{s.name}: {fmt(a, chart.format)}" for s, a in zip(series, amounts, strict=True))
        return c.svg(height, chart.title, desc), lay.warnings

    # Several wholes: one 100% bar per row, parts in the same order and colors in each.
    top = lay.header([LegendItem(nm, colors[nm]) for nm in names])
    label_w = min(max(text_width(s, CATEGORY + 0.5) for s in wholes) + 4, (lay.right - lay.left) * 0.3)
    row = 52.0
    height = chart.height or math.ceil(top + row * len(wholes) + lay.footer_height())
    x0 = lay.left + label_w + 14
    width_all = lay.right - x0
    for r_i, whole in enumerate(wholes):
        cy = top + row * r_i + row / 2 - 6
        c.text(x0 - 14, cy + 4.5, ellipsize(whole, CATEGORY + 0.5, 400, label_w), size=CATEGORY + 0.5, anchor="end")
        amounts = [max(s.values[r_i] or 0, 0) for s in series]
        total = sum(amounts) or 1
        x = x0
        width = width_all - 2 * (len([a for a in amounts if a]) - 1)
        for s, amount in zip(series, amounts, strict=True):
            w = amount / total * width
            if w <= 0:
                continue
            c.path(rrect(x, cy - 14, w, 28, 4, 4, 4, 4), colors[s.name])
            share = f"{amount / total * 100:.0f}%"
            if text_width(share, NOTE, 600) + 16 <= w:
                c.text(x + 8, cy + 4, share, size=NOTE, weight=600, fill=ink_on(colors[s.name]), tabular=True)
            x += w + 2
    lay.footer(height)
    return c.svg(height, chart.title, _describe(chart)), lay.warnings


# --- KPI tiles --------------------------------------------------------------------------------------


def kpi(chart: Chart) -> tuple[str, list[str]]:
    t = LIGHT if chart.theme == "light" else DARK
    c = Canvas(chart.width, t)
    lay = Layout(chart, c)
    tiles = chart.tiles or []
    top = lay.header([])
    per_row = len(tiles) if len(tiles) <= 4 else 3
    rows = math.ceil(len(tiles) / per_row)
    gap = 16.0
    tile_w = (lay.right - lay.left - gap * (per_row - 1)) / per_row
    has_trend = any(tile.trend for tile in tiles)
    has_delta = any(tile.delta is not None for tile in tiles)
    tile_h = 96 + (22 if has_delta else 0) + (58 if has_trend else 0)
    height = chart.height or math.ceil(top + rows * tile_h + (rows - 1) * gap + lay.footer_height())
    value_size = 42 if per_row <= 2 else 35 if per_row == 3 else 30
    for i, tile in enumerate(tiles):
        x = lay.left + (tile_w + gap) * (i % per_row)
        y = top + (tile_h + gap) * (i // per_row)
        c.add(f'<rect x="{n(x + 0.5)}" y="{n(y + 0.5)}" width="{n(tile_w - 1)}" height="{n(tile_h - 1)}" rx="14" '
              f'fill="{t.surface}" stroke="{t.border}"/>')
        ix = x + 22
        c.text(ix, y + 30, ellipsize(tile.label, LABEL, 500, tile_w - 44), size=LABEL, weight=500, fill=t.ink2)
        f = tile.format or chart.format
        value = fmt(tile.value, f)
        size = value_size
        while text_width(value, size, 600) > tile_w - 44 and size > 19:
            size -= 2
        c.text(ix, y + 36 + size * 0.95, value, size=size, weight=600, spacing=-1)
        cy = y + 36 + size * 0.95 + 13
        if tile.delta is not None:
            up = tile.delta > 0
            good = (tile.delta >= 0) == (tile.good == "up") if tile.delta else None
            color = t.ink2 if good is None else t.good if good else t.bad
            arrow = "▲" if up else "▼" if tile.delta < 0 else "●"
            delta = (f"{MINUS if tile.delta < 0 else '+'}{abs(tile.delta):.1f}%" if tile.delta_unit == "percent"
                     else fmt(tile.delta, f, signed=True))
            c.text(ix, cy + 12, f"{arrow} {delta}", size=LABEL, weight=600, fill=color, tabular=True)
            if tile.delta_label:
                w = text_width(f"{arrow} {delta}", LABEL, 600)
                c.text(ix + w + 8, cy + 12, ellipsize(tile.delta_label, LEGEND, 400, tile_w - 52 - w), size=LEGEND, fill=t.ink2)
            cy += 22
        if tile.trend and len(tile.trend) > 1:
            sx0, sx1 = ix, x + tile_w - 22
            sy0, sy1 = y + tile_h - 62, y + tile_h - 20
            lo, hi = min(tile.trend), max(tile.trend)
            span = (hi - lo) or 1
            pts = [(sx0 + (sx1 - sx0) * k / (len(tile.trend) - 1), sy1 - (v - lo) / span * (sy1 - sy0))
                   for k, v in enumerate(tile.trend)]
            accent = t.series[0]
            gid = f"spark-{i}"
            c.defs.append(f'<linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{accent}" '
                          f'stop-opacity="0.16"/><stop offset="1" stop-color="{accent}" stop-opacity="0"/></linearGradient>')
            c.path(line_path(pts, True) + f"L{n(sx1)},{n(sy1 + 4)}L{n(sx0)},{n(sy1 + 4)}Z", f"url(#{gid})")
            c.path(line_path(pts, True), "none", stroke=t.muted if t is LIGHT else t.axis, stroke_width=2,
                   stroke_linecap="round", stroke_linejoin="round")
            c.path(line_path(pts[-2:], False), "none", stroke=accent, stroke_width=2.5, stroke_linecap="round")
            c.dot(pts[-1][0], pts[-1][1], accent, 4)
    lay.footer(height)
    desc = "; ".join(f"{tile.label}: {fmt(tile.value, tile.format or chart.format)}" for tile in tiles)
    return c.svg(height, chart.title, desc), lay.warnings


RENDERERS = {
    "column": column, "bar": bar, "line": line, "area": line, "scatter": scatter,
    "waterfall": waterfall, "segmented": segmented, "kpi": kpi,
}


LAYOUT_WIDTH = 960  # The type scale is set for this width.


def render(chart: Chart) -> tuple[str, list[str]]:
    """The chart as a standalone SVG document, and any layout warnings for the model.

    A chart wider than LAYOUT_WIDTH is laid out at that width and scaled up, rather than spreading the same
    text over a larger canvas: shown in the app or on a slide, a 1200px chart would otherwise shrink its
    labels to 80%.
    """
    if chart.width <= LAYOUT_WIDTH:
        return RENDERERS[chart.type](chart)
    scale = chart.width / LAYOUT_WIDTH
    height = round(chart.height / scale) if chart.height else None
    svg, warnings = RENDERERS[chart.type](chart.model_copy(update={"width": LAYOUT_WIDTH, "height": height}))
    size = re.match(r'<svg [^>]*?width="([\d.]+)" height="([\d.]+)"', svg)
    assert size, "Canvas.svg writes width and height first"
    out_h = round(float(size.group(2)) * scale)
    start, end = size.span(1)[0], size.span(2)[1]
    return svg[:start] + f'{chart.width}" height="{out_h}' + svg[end:], warnings
