---
name: data-visualization
description: Create presentation-quality charts, diagrams and infographics, shown to the user as images they can download. Use whenever the user asks to chart, plot, graph, visualize, illustrate or "show" data or an idea, or wants a visual for a slide, report or audience.
allowed-tools: render_chart show_svg
---

# Data visualization

Loading this skill gives you two tools. Each shows its visual in the conversation as an image the user
can download as SVG or PNG:

- `render_chart` draws a chart from data: column, bar, line, area, scatter, waterfall, segmented
  (part to whole) and kpi (stat tiles). It handles layout, axes, label placement and colors. **Use it for
  every chart it can draw.**
- `show_svg` shows an SVG you write yourself: diagrams, process flows, timelines, comparisons,
  infographics, and chart forms `render_chart` doesn't offer (heatmap, slope chart, dumbbell, small
  multiples). Read `references/svg-design.md` before you write one.

The audience is the point: every visual must make one idea obvious at a glance, and look like it came from
a professional design team.

## Workflow

1. **Get the numbers right first.** Read the data (for example with `file_access_read`) and compute what
   you'll plot with the tools or scripts that cover it. Never estimate values you could compute.
2. **Decide the one message.** Write it as the title: a full sentence stating the takeaway, such as
   "North overtook South in March", not a label such as "Sales by region". Put what is measured, the
   units and the period in the subtitle.
3. **Pick the form from the message**, using `references/chart-guide.md`. Usually: change over time is a
   line; comparing items is a bar (ranked, largest first) or a column (a few periods); one number is a
   kpi tile; a total being built up or broken down is a waterfall; shares of one whole are segmented.
4. **Use emphasis.** If the message is about one category or series, set `highlight` to it so everything
   else turns gray. Add at most three short `annotations` for events that explain the data, and
   `reference_lines` for targets.
5. **Call the tool, then read its result.** It lists any layout problems found. Fix them and call the
   tool again; a visual with an overflowing or colliding label is not finished.
6. **Reply briefly.** One to three sentences on what the visual shows and why it matters. Don't repeat
   every number in it, and don't describe its colors.

## Rules

- One idea per visual. Two messages need two visuals.
- At most 8 series, and 1-4 read best. Fold small ones into "Other". A scatter plot takes at most 3 groups.
- Never two value axes on one chart. Show two measures with different scales as two charts, or index both
  to 100 at the start.
- Bars always start at zero. Order categories by value unless they have a natural order (months, age bands).
- Format numbers for the reader: `format.unit` currency or percent, and round them (no "$12,345.67" on
  an axis). Percent values are given as shown: 12.5 means 12.5%.
- Use the light theme unless the user asks for dark, for example to match dark slides.
- Name the source in `source` whenever the data came from a file, a tool or the web.
- Don't use a pie or donut chart. Use segmented for shares of one whole, and bar for comparing shares.
  If the user insists on a donut, draw it with `show_svg` using the recipe in `references/svg-design.md`.

References: `references/chart-guide.md` says which chart to use and has a spec example for each type;
`references/svg-design.md` has the design system and recipes for SVG you write yourself.
