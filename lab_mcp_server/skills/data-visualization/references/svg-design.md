# SVG design system

Rules and recipes for visuals you draw yourself with `show_svg`. Follow them exactly: they are what makes
a visual look designed rather than generated. For any chart `render_chart` can draw, use it instead.

## Canvas

- Width 960. Height to fit the content: 540 for a 16:9 slide, less for a short diagram (360-460), at most
  ~900. Set `viewBox="0 0 960 H"` on the root `<svg>` with `xmlns="http://www.w3.org/2000/svg"`.
- First child `<title>` (the takeaway), then a background:
  `<rect width="100%" height="100%" fill="#ffffff"/>`. Without one, the downloaded PNG is transparent.
- Margins: 40px on every side. Nothing (including text) goes outside them.
- Spacing in multiples of 4 and 8. Align every left edge to a few vertical lines (x=40, a column edge).
- Set the font once on the root: `font-family="system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"`.
  Never a serif or display face.

## Type scale

| Role | Size | Weight | Color (light / dark) |
|---|---|---|---|
| Eyebrow (optional, uppercase, `letter-spacing="1"`) | 11.4 | 600 | #666666 / #9c9c9c |
| Title: the takeaway, one sentence, `letter-spacing="-0.3"` | 22.4 | 600 | #191919 / #efefef |
| Subtitle: what, units, period | 13.6 | 400 | #666666 / #9c9c9c |
| Heading inside the visual (card or node title) | 14-15 | 600 | #191919 / #efefef |
| Body, labels, axis ticks | 12.3-13.2 | 400 | #666666 / #9c9c9c |
| Emphasized value | 13.2-14 | 600 | #191919 / #efefef |
| Hero number (one per visual at most) | 32-45 | 600 | #191919 / #efefef |
| Source or note, at the bottom | 11.4 | 400 | #666666 / #9c9c9c |

Nothing smaller than 11.4px: a visual is usually shown smaller than it's drawn, in the app or on a slide, and
small text is the first thing to become unreadable. Title baseline at y=60, subtitle at y=84, content from
y=124 or so, source 24px above the bottom edge.

## Color

Text is only ever ink (#191919, #666666 or white inside a dark fill). Never color text with a series color.

| Role | Light | Dark |
|---|---|---|
| Background | #ffffff | #191919 |
| Card fill / border | #ffffff, stroke `rgba(11,11,11,0.10)` | #191919, stroke `rgba(255,255,255,0.10)` |
| Tinted card (the one to notice) | #eef5fd, stroke #257de0 | #12253d, stroke #338ced |
| Gridline / track | #e7e7e7 | #303030 |
| Axis, connector, arrow | #c2c2c2 | #474747 |
| De-emphasized marks | #d3d3d3 | #474747 |

Categorical, in this order only (never reorder, never invent a ninth color):

| Slot | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| Light | #257de0 | #f47230 | #00b894 | #f2a600 | #ee7fac | #008a17 | #6a4ce2 | #ec4647 |
| Dark | #338ced | #e76624 | #00a888 | #d28e05 | #e24d8b | #0aac23 | #9887ef | #eb6263 |

- **Emphasis is the default.** One accent (#257de0) for the thing the visual is about; everything else
  in gray. Use several categorical colors only when the categories themselves are the subject.
- **Sequential (amounts, heatmaps):** one blue, light to dark: #cce3fd #b6d5f8 #9dc8f7 #84b9f3 #6aabf1
  #519ced #338ced #257de0 #2370cd #1b64be #1757ac #0f4a96 #0e3d7e. White text from #338ced darker.
- **Diverging (above/below a midpoint):** blues for one side, reds (#f9c6c6 #f28c8c #ec4647 #c42b2c) for the
  other, gray #efefef at the midpoint.
- **Status** only when a color means good or bad, always with a word or icon too: good #0aac23, warning
  #fbb315, serious #f18a59, critical #dc3c3d. Text for good news #006c10, for bad #d03a3b.
- Label inside a colored fill: white, except near-black #0b0b0b on yellow (#f2a600) and light blues.

## Marks

- Bars: rounded only at the data end (radius 4-6), square at the baseline. Leave air between bars.
- Lines: 2-3px, `stroke-linecap="round" stroke-linejoin="round"`. The emphasized line 3px, others 2px.
- Dots: r 4-6 with a 2px ring in the background color: `stroke="#ffffff" stroke-width="2"`.
- Gridlines: 1px solid #e7e7e7. Never dashed (dashes mean a target or a projection).
- Cards: `rx="14"`, 1px hairline border, no drop shadows. Touching fills get a 2px gap, not an outline.
- Arrows: 1.6px #c2c2c2 with an open chevron marker (see the flow recipe). No gradients, glows, 3D or
  clip art. Area fills at most 10-20% opacity.

## Text fitting: check before you call the tool

You can't see the result, so measure. A character is about **0.55 x font size** wide (0.6 for bold or
digits-heavy text): 20 characters at 12.3px is about 135px. Make every box at least that wide plus 16px of
padding on each side, and wrap longer text into lines yourself, one `<text>` per line, 1.3-1.4 x the font
size apart. SVG never wraps text for you. Keep labels to a few words.

`show_svg` returns problems it finds: text outside the canvas, overlapping text, text under 10px, no
background. Fix every one and call it again. Avoid `transform="rotate(...)"` on text: rotated labels are
hard to read, and they can't be checked.

## Layout patterns

- **Process / flow:** 3-5 equal cards in a row with numbered circles and chevron arrows between them.
  Tint the final or key step.
- **Timeline:** one horizontal track, milestones as dots, dates above in gray, names below in ink.
- **Comparison:** 2-3 cards side by side with the same rows in the same order; tint the recommended one
  and say why in its first line.
- **Hierarchy / org:** boxes top-down, connectors with right angles (`H`/`V` path commands), at most 3 levels.
- **Big number:** a hero figure with a one-line explanation under it and a small supporting chart.
- **Heatmap:** a grid of cells with a 2px gap and radius 4, the sequential ramp, row and column labels in
  gray, a legend of 4-5 swatches, and only the cells that matter labeled.
- **Slope chart (before and after):** two vertical rules, one line per item, labels with values at both ends.

## Recipes

Copy the structure, then change the content, positions and sizes.

### Process flow

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 400" font-family="system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif">
  <title>How a loan application is decided</title>
  <rect width="100%" height="100%" fill="#ffffff"/>
  <defs>
    <marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">
      <path d="M1,1 L9,5 L1,9" fill="none" stroke="#c2c2c2" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
    </marker>
  </defs>
  <text x="40" y="60" font-size="22.4" font-weight="600" fill="#191919" letter-spacing="-0.3">A decision in four steps, most within a day</text>
  <text x="40" y="84" font-size="13.6" fill="#666666">How a loan application moves from submission to an offer</text>
  <g transform="translate(40,136)">
    <rect width="194" height="180" rx="14" fill="#ffffff" stroke="rgba(11,11,11,0.10)"/>
    <circle cx="34" cy="36" r="16" fill="#257de0"/>
    <text x="34" y="41" font-size="13.2" font-weight="600" fill="#ffffff" text-anchor="middle">1</text>
    <text x="18" y="84" font-size="15" font-weight="600" fill="#191919">Apply</text>
    <text x="18" y="108" font-size="12.8" fill="#666666">Income, debts and</text>
    <text x="18" y="126" font-size="12.8" fill="#666666">the amount needed</text>
    <text x="18" y="160" font-size="12.3" font-weight="600" fill="#191919">10 minutes</text>
  </g>
  <line x1="240" y1="226" x2="268" y2="226" stroke="#c2c2c2" stroke-width="1.6" marker-end="url(#arrow)"/>
  <g transform="translate(275,136)">
    <rect width="194" height="180" rx="14" fill="#ffffff" stroke="rgba(11,11,11,0.10)"/>
    <circle cx="34" cy="36" r="16" fill="#257de0"/>
    <text x="34" y="41" font-size="13.2" font-weight="600" fill="#ffffff" text-anchor="middle">2</text>
    <text x="18" y="84" font-size="15" font-weight="600" fill="#191919">Verify</text>
    <text x="18" y="108" font-size="12.8" fill="#666666">Identity, payslips</text>
    <text x="18" y="126" font-size="12.8" fill="#666666">and bank statements</text>
    <text x="18" y="160" font-size="12.3" font-weight="600" fill="#191919">2 hours</text>
  </g>
  <line x1="475" y1="226" x2="503" y2="226" stroke="#c2c2c2" stroke-width="1.6" marker-end="url(#arrow)"/>
  <g transform="translate(510,136)">
    <rect width="194" height="180" rx="14" fill="#ffffff" stroke="rgba(11,11,11,0.10)"/>
    <circle cx="34" cy="36" r="16" fill="#257de0"/>
    <text x="34" y="41" font-size="13.2" font-weight="600" fill="#ffffff" text-anchor="middle">3</text>
    <text x="18" y="84" font-size="15" font-weight="600" fill="#191919">Assess</text>
    <text x="18" y="108" font-size="12.8" fill="#666666">Affordability and</text>
    <text x="18" y="126" font-size="12.8" fill="#666666">the stress test</text>
    <text x="18" y="160" font-size="12.3" font-weight="600" fill="#191919">4 hours</text>
  </g>
  <line x1="710" y1="226" x2="738" y2="226" stroke="#c2c2c2" stroke-width="1.6" marker-end="url(#arrow)"/>
  <g transform="translate(745,136)">
    <rect width="175" height="180" rx="14" fill="#eef5fd" stroke="#257de0" stroke-width="1.5"/>
    <circle cx="34" cy="36" r="16" fill="#257de0"/>
    <text x="34" y="41" font-size="13.2" font-weight="600" fill="#ffffff" text-anchor="middle">4</text>
    <text x="18" y="84" font-size="15" font-weight="600" fill="#191919">Offer</text>
    <text x="18" y="108" font-size="12.8" fill="#666666">Rate, term and</text>
    <text x="18" y="126" font-size="12.8" fill="#666666">monthly payment</text>
    <text x="18" y="160" font-size="12.3" font-weight="600" fill="#191919">Same day</text>
  </g>
  <text x="40" y="364" font-size="11.4" fill="#666666">Typical times; complex applications take longer.</text>
</svg>
```

### Timeline

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 360" font-family="system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif">
  <title>Debt-free in 26 months</title>
  <rect width="100%" height="100%" fill="#ffffff"/>
  <text x="40" y="60" font-size="22.4" font-weight="600" fill="#191919" letter-spacing="-0.3">Debt-free in 26 months with the avalanche plan</text>
  <text x="40" y="84" font-size="13.6" fill="#666666">When each debt is paid off, paying $600 a month</text>
  <line x1="60" y1="200" x2="900" y2="200" stroke="#257de0" stroke-width="4" stroke-linecap="round"/>
  <g>
    <circle cx="60" cy="200" r="7" fill="#257de0" stroke="#ffffff" stroke-width="3"/>
    <text x="60" y="170" font-size="12.3" fill="#666666" text-anchor="start">Today</text>
    <text x="60" y="236" font-size="14.1" font-weight="600" fill="#191919" text-anchor="start">$13,300 owed</text>
  </g>
  <g>
    <circle cx="286" cy="200" r="7" fill="#257de0" stroke="#ffffff" stroke-width="3"/>
    <text x="286" y="170" font-size="12.3" fill="#666666" text-anchor="middle">Month 7</text>
    <text x="286" y="236" font-size="14.1" font-weight="600" fill="#191919" text-anchor="middle">Credit card</text>
    <text x="286" y="256" font-size="12.3" fill="#666666" text-anchor="middle">22.9% APR</text>
  </g>
  <g>
    <circle cx="512" cy="200" r="7" fill="#257de0" stroke="#ffffff" stroke-width="3"/>
    <text x="512" y="170" font-size="12.3" fill="#666666" text-anchor="middle">Month 14</text>
    <text x="512" y="236" font-size="14.1" font-weight="600" fill="#191919" text-anchor="middle">Personal loan</text>
    <text x="512" y="256" font-size="12.3" fill="#666666" text-anchor="middle">11.5% APR</text>
  </g>
  <g>
    <circle cx="706" cy="200" r="7" fill="#257de0" stroke="#ffffff" stroke-width="3"/>
    <text x="706" y="170" font-size="12.3" fill="#666666" text-anchor="middle">Month 20</text>
    <text x="706" y="236" font-size="14.1" font-weight="600" fill="#191919" text-anchor="middle">Car loan</text>
    <text x="706" y="256" font-size="12.3" fill="#666666" text-anchor="middle">6.9% APR</text>
  </g>
  <g>
    <circle cx="900" cy="200" r="11" fill="#257de0" stroke="#ffffff" stroke-width="3"/>
    <text x="900" y="170" font-size="12.3" fill="#666666" text-anchor="end">Month 26</text>
    <text x="900" y="236" font-size="14.1" font-weight="600" fill="#191919" text-anchor="end">Debt-free</text>
    <text x="900" y="256" font-size="12.3" fill="#666666" text-anchor="end">$1,912 interest in total</text>
  </g>
  <text x="40" y="324" font-size="11.4" fill="#666666">Source: payoff_plan.py on debts.csv</text>
</svg>
```

### Heatmap

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 420" font-family="system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif">
  <title>Gadget sales peak late in the week</title>
  <rect width="100%" height="100%" fill="#ffffff"/>
  <text x="40" y="60" font-size="22.4" font-weight="600" fill="#191919" letter-spacing="-0.3">Sales peak on Friday afternoons</text>
  <text x="40" y="84" font-size="13.6" fill="#666666">Average orders per hour, by weekday and time of day</text>
  <g font-size="12.3" fill="#666666">
    <text x="128" y="148" text-anchor="end">Mon</text>
    <text x="128" y="194" text-anchor="end">Wed</text>
    <text x="128" y="240" text-anchor="end">Fri</text>
    <text x="128" y="286" text-anchor="end">Sun</text>
  </g>
  <g font-size="12.3" fill="#666666" text-anchor="middle">
    <text x="205" y="320">Morning</text><text x="375" y="320">Midday</text>
    <text x="545" y="320">Afternoon</text><text x="715" y="320">Evening</text>
  </g>
  <g>
    <rect x="140" y="122" width="168" height="44" rx="4" fill="#cce3fd"/><rect x="310" y="122" width="168" height="44" rx="4" fill="#9dc8f7"/>
    <rect x="480" y="122" width="168" height="44" rx="4" fill="#84b9f3"/><rect x="650" y="122" width="168" height="44" rx="4" fill="#b6d5f8"/>
    <rect x="140" y="168" width="168" height="44" rx="4" fill="#b6d5f8"/><rect x="310" y="168" width="168" height="44" rx="4" fill="#84b9f3"/>
    <rect x="480" y="168" width="168" height="44" rx="4" fill="#519ced"/><rect x="650" y="168" width="168" height="44" rx="4" fill="#9dc8f7"/>
    <rect x="140" y="214" width="168" height="44" rx="4" fill="#9dc8f7"/><rect x="310" y="214" width="168" height="44" rx="4" fill="#338ced"/>
    <rect x="480" y="214" width="168" height="44" rx="4" fill="#0f4a96"/><rect x="650" y="214" width="168" height="44" rx="4" fill="#2370cd"/>
    <rect x="140" y="260" width="168" height="44" rx="4" fill="#cce3fd"/><rect x="310" y="260" width="168" height="44" rx="4" fill="#b6d5f8"/>
    <rect x="480" y="260" width="168" height="44" rx="4" fill="#9dc8f7"/><rect x="650" y="260" width="168" height="44" rx="4" fill="#cce3fd"/>
  </g>
  <text x="564" y="241" font-size="13.2" font-weight="600" fill="#ffffff" text-anchor="middle">148 orders</text>
  <g transform="translate(836,122)">
    <text x="0" y="12" font-size="11.4" fill="#666666">Orders/hour</text>
    <rect x="0" y="24" width="14" height="22" rx="3" fill="#0f4a96"/><text x="22" y="40" font-size="11.4" fill="#666666">140+</text>
    <rect x="0" y="50" width="14" height="22" rx="3" fill="#338ced"/><text x="22" y="66" font-size="11.4" fill="#666666">100</text>
    <rect x="0" y="76" width="14" height="22" rx="3" fill="#84b9f3"/><text x="22" y="92" font-size="11.4" fill="#666666">60</text>
    <rect x="0" y="102" width="14" height="22" rx="3" fill="#cce3fd"/><text x="22" y="118" font-size="11.4" fill="#666666">20</text>
  </g>
  <text x="40" y="384" font-size="11.4" fill="#666666">Source: order log, Jan–Apr 2026</text>
</svg>
```

### Slope chart

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 480" font-family="system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif">
  <title>Only South lost share</title>
  <rect width="100%" height="100%" fill="#ffffff"/>
  <text x="40" y="60" font-size="22.4" font-weight="600" fill="#191919" letter-spacing="-0.3">South was the only region to lose share</text>
  <text x="40" y="84" font-size="13.6" fill="#666666">Share of revenue, January vs April 2026</text>
  <text x="330" y="134" font-size="12.3" font-weight="600" fill="#666666" text-anchor="middle">January</text>
  <text x="630" y="134" font-size="12.3" font-weight="600" fill="#666666" text-anchor="middle">April</text>
  <line x1="330" y1="150" x2="330" y2="420" stroke="#e7e7e7"/>
  <line x1="630" y1="150" x2="630" y2="420" stroke="#e7e7e7"/>
  <line x1="330" y1="300" x2="630" y2="232" stroke="#d3d3d3" stroke-width="2.25"/>
  <line x1="330" y1="330" x2="630" y2="318" stroke="#d3d3d3" stroke-width="2.25"/>
  <line x1="330" y1="190" x2="630" y2="372" stroke="#257de0" stroke-width="3" stroke-linecap="round"/>
  <circle cx="330" cy="300" r="5" fill="#d3d3d3" stroke="#ffffff" stroke-width="2"/><circle cx="630" cy="232" r="5" fill="#d3d3d3" stroke="#ffffff" stroke-width="2"/>
  <circle cx="330" cy="330" r="5" fill="#d3d3d3" stroke="#ffffff" stroke-width="2"/><circle cx="630" cy="318" r="5" fill="#d3d3d3" stroke="#ffffff" stroke-width="2"/>
  <circle cx="330" cy="190" r="6" fill="#257de0" stroke="#ffffff" stroke-width="2"/><circle cx="630" cy="372" r="6" fill="#257de0" stroke="#ffffff" stroke-width="2"/>
  <g font-size="13.2" text-anchor="end">
    <text x="314" y="195" font-weight="600" fill="#191919">South  41%</text>
    <text x="314" y="305" fill="#666666">North  31%</text>
    <text x="314" y="335" fill="#666666">West  28%</text>
  </g>
  <g font-size="13.2">
    <text x="646" y="237" fill="#666666">36%  North</text>
    <text x="646" y="323" fill="#666666">31%  West</text>
    <text x="646" y="377" font-weight="600" fill="#191919">33%  South</text>
  </g>
  <text x="40" y="452" font-size="11.4" fill="#666666">Source: sales.csv</text>
</svg>
```

### Donut (only when the user insists on one)

Each segment is a circle with `stroke-dasharray="LENGTH GAP"` and `stroke-dashoffset="-START"`, where the
circumference is 2 x pi x r (816.8 for r=130), LENGTH is the share x circumference minus 2 (the gap
between segments), GAP is the circumference minus LENGTH, and START is the sum of the earlier
segments' lengths plus their gaps. At most 6 segments, the biggest first, starting at 12 o'clock. Put
the total in the middle and a legend with values and shares beside it.

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 460" font-family="system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif">
  <title>Housing is almost half of spending</title>
  <rect width="100%" height="100%" fill="#ffffff"/>
  <text x="40" y="60" font-size="22.4" font-weight="600" fill="#191919" letter-spacing="-0.3">Housing is almost half of monthly spending</text>
  <text x="40" y="84" font-size="13.6" fill="#666666">Monthly budget, USD</text>
  <g transform="translate(250,270)" fill="none" stroke-width="44">
    <!-- r=130, circumference 816.8. Each arc: dasharray "length gap", dashoffset = -(start). 2px gaps. -->
    <circle r="130" stroke="#257de0" stroke-dasharray="379.2 437.6" stroke-dashoffset="0" transform="rotate(-90)"/>
    <circle r="130" stroke="#f47230" stroke-dasharray="134.1 682.7" stroke-dashoffset="-381.2" transform="rotate(-90)"/>
    <circle r="130" stroke="#00b894" stroke-dasharray="92.9 723.9" stroke-dashoffset="-517.3" transform="rotate(-90)"/>
    <circle r="130" stroke="#f2a600" stroke-dasharray="107.0 709.8" stroke-dashoffset="-612.2" transform="rotate(-90)"/>
    <circle r="130" stroke="#ee7fac" stroke-dasharray="52.5 764.3" stroke-dashoffset="-721.2" transform="rotate(-90)"/>
    <circle r="130" stroke="#008a17" stroke-dasharray="39.6 777.2" stroke-dashoffset="-775.7" transform="rotate(-90)"/>
  </g>
  <text x="250" y="270" font-size="32" font-weight="600" fill="#191919" text-anchor="middle">$4,500</text>
  <text x="250" y="296" font-size="13.2" fill="#666666" text-anchor="middle">per month</text>
  <g transform="translate(520,160)" font-size="14.1">
    <rect y="0" width="12" height="12" rx="3" fill="#257de0"/><text x="22" y="11" fill="#191919" font-weight="500">Housing</text><text x="380" y="11" fill="#191919" text-anchor="end" font-weight="600">47%</text><text x="300" y="11" fill="#666666" text-anchor="end">$2,100</text>
    <rect y="40" width="12" height="12" rx="3" fill="#f47230"/><text x="22" y="51" fill="#191919" font-weight="500">Food</text><text x="380" y="51" fill="#191919" text-anchor="end" font-weight="600">17%</text><text x="300" y="51" fill="#666666" text-anchor="end">$750</text>
    <rect y="80" width="12" height="12" rx="3" fill="#00b894"/><text x="22" y="91" fill="#191919" font-weight="500">Transport</text><text x="380" y="91" fill="#191919" text-anchor="end" font-weight="600">12%</text><text x="300" y="91" fill="#666666" text-anchor="end">$520</text>
    <rect y="120" width="12" height="12" rx="3" fill="#f2a600"/><text x="22" y="131" fill="#191919" font-weight="500">Savings</text><text x="380" y="131" fill="#191919" text-anchor="end" font-weight="600">13%</text><text x="300" y="131" fill="#666666" text-anchor="end">$600</text>
    <rect y="160" width="12" height="12" rx="3" fill="#ee7fac"/><text x="22" y="171" fill="#191919" font-weight="500">Fun</text><text x="380" y="171" fill="#191919" text-anchor="end" font-weight="600">7%</text><text x="300" y="171" fill="#666666" text-anchor="end">$300</text>
    <rect y="200" width="12" height="12" rx="3" fill="#008a17"/><text x="22" y="211" fill="#191919" font-weight="500">Other</text><text x="380" y="211" fill="#191919" text-anchor="end" font-weight="600">5%</text><text x="300" y="211" fill="#666666" text-anchor="end">$230</text>
  </g>
</svg>
```
