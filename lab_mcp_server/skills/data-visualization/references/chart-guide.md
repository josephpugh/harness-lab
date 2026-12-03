# Chart guide

How to choose a chart, write it, and fill in a `render_chart` spec. The renderer applies the visual design
(palette, type, spacing, marks), so your job is the form, the words and the emphasis.

## 1. Is it even a chart?

| The data is... | Use | Not |
|---|---|---|
| One headline number, maybe with a trend | `kpi` with one tile | A one-bar chart |
| 2-6 headline numbers | `kpi` with a tile each | A grouped bar chart |
| One whole split into at most 6 parts | `segmented` | A pie or donut |
| A process, sequence, hierarchy or idea | A diagram with `show_svg` | A chart |
| More than ~7 categories that all matter, or exact values to look up | A Markdown table in your reply | A crowded chart |

## 2. The job picks the chart

| The reader must... | Type | Notes |
|---|---|---|
| See a trend over time | `line` | 4+ time points. Up to 4 series read well; highlight the one that matters. |
| See one or two trends as volume (savings, balances, cumulative totals) | `area` | Starts at zero. |
| Compare a few periods or groups | `column` | Up to ~12 columns. Grouped for 2-3 series, `stacked` when the total matters. |
| Compare or rank items, or names are long | `bar` | `sort: "desc"`. Scales to ~20 rows; height fits automatically. |
| See how a total is built up or broken down (pay to take-home, budget to actual) | `waterfall` | First and last steps are `total: true`. |
| See shares of one whole | `segmented` | Parts as `categories`, amounts as one series. Or several wholes as rows. |
| See a relationship between two measures | `scatter` | Label only the few points worth naming. `trendline` if the relationship is the point. |
| Track one item against the others | any, with `highlight` | Everything else turns gray. Often the clearest choice. |

## 3. Write it

- **Title: the takeaway, as a sentence.** "Credit card debt costs the most interest", "Savings pass $50K
  in month 30". A reader who sees only the title should get the message. Keep it under ~70 characters.
- **Subtitle: what, units, period.** "Annual interest by debt, USD, 2026".
- **Eyebrow (optional):** a small context label above the title, such as "Q2 review" or "Scenario B".
- **Source:** "Source: sales.csv", "Figures from the tax-planning skill", or the publication.
- **Category labels:** short. "Jan" not "January 2026" (put the year in the subtitle). Long names belong
  in a `bar` chart.
- **Series names:** short nouns, such as "North", "Gadgets". They label the legend and line ends.
- **Annotations:** at most 3, each a few words naming a cause: "Price cut", "New line launched".

## 4. Emphasis and labels

- `highlight` names a category (for one series) or a series. Use it whenever the message is about one item.
- `labels: "auto"` (the default) labels every bar of a single-series or stacked bar or column chart and
  hides the then-redundant value axis, and labels each line where it ends. Use `"none"` for dense charts.
- Several series get a legend automatically, and line charts also label each line at its end.

## 5. Numbers

- `format: {"unit": "currency"}` gives $1,284 and $12.9K. `{"unit": "percent"}` gives 12.5% (pass 12.5).
  `{"suffix": " hrs"}` for other units. `decimals` fixes the decimals.
- Pass full values (15370, not 15.37 with a "K" suffix): the renderer compacts large numbers itself.
- Values in a chart share one style: all compacted (95K) once any reaches 100,000, otherwise in full.

## Spec examples

**Line, with a highlight and an annotation**
```json
{"type": "line", "title": "Gadgets kept growing while widgets stalled",
 "subtitle": "Monthly revenue by product line, USD, 2025",
 "categories": ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"],
 "series": [{"name": "Gadgets", "values": [42000,45000,47000,52000,55000,61000,64000,70000,73000,79000,84000,92000]},
            {"name": "Widgets", "values": [60000,61000,63000,62000,64000,63000,61000,62000,60000,61000,59000,58000]}],
 "format": {"unit": "currency"}, "highlight": "Gadgets",
 "annotations": [{"category": "Jun", "series": "Gadgets", "text": "New gadget line launched"}],
 "source": "Source: finance system"}
```

**Column, grouped**
```json
{"type": "column", "title": "North pulled ahead as South's sales fell",
 "subtitle": "Monthly revenue by region, USD, Jan-Apr 2026", "categories": ["Jan","Feb","Mar","Apr"],
 "series": [{"name": "North", "values": [10800,12240,14510,15370]},
            {"name": "South", "values": [11350,10520,9380,9290]}],
 "format": {"unit": "currency"}, "source": "Source: sales.csv"}
```

**Bar, ranked, one item emphasized**
```json
{"type": "bar", "title": "Credit card debt costs the most interest", "subtitle": "Annual interest by debt, USD",
 "categories": ["Credit card","Car loan","Personal loan","Student loan"],
 "series": [{"name": "Interest", "values": [1150,410,620,280]}],
 "format": {"unit": "currency"}, "sort": "desc", "highlight": "Credit card"}
```

**Area, with a target**
```json
{"type": "area", "title": "Savings pass $50K in month 30", "subtitle": "Projected balance, USD",
 "categories": ["M0","M6","M12","M18","M24","M30","M36"],
 "series": [{"name": "Balance", "values": [0,9400,19800,31000,43200,56400,70500]}],
 "format": {"unit": "currency"}, "reference_lines": [{"value": 50000, "label": "Goal"}]}
```

**Waterfall**
```json
{"type": "waterfall", "title": "Taxes take a fifth of a $95,000 salary", "subtitle": "Single filer, 2026, USD",
 "steps": [{"label": "Gross salary", "value": 95000, "total": true}, {"label": "Federal tax", "value": -12100},
           {"label": "Social Security", "value": -5890}, {"label": "Medicare", "value": -1378},
           {"label": "Take-home", "total": true}],
 "format": {"unit": "currency"}, "source": "Figures from the tax-planning skill"}
```

**Segmented (one whole)**
```json
{"type": "segmented", "title": "Housing is almost half of monthly spending", "subtitle": "Monthly budget, USD",
 "categories": ["Housing","Food","Transport","Savings","Fun","Other"],
 "series": [{"name": "Spend", "values": [2100,750,520,600,300,230]}], "format": {"unit": "currency"}}
```
For several wholes (for example each region's product mix), give the wholes as `categories` and one
series per part.

**KPI tiles**
```json
{"type": "kpi", "eyebrow": "April 2026", "title": "Revenue is up, but margins slipped",
 "tiles": [{"label": "Revenue", "value": 24660, "format": {"unit": "currency"}, "delta": 4.9,
            "delta_label": "vs March", "trend": [21000,22500,22000,23400,23500,24660]},
           {"label": "Gross margin", "value": 38.2, "format": {"unit": "percent"}, "delta": -1.4,
            "delta_label": "vs March", "trend": [41,40.5,40,39.6,38.9,38.2]}]}
```
`delta` is a percent change unless `delta_unit` is "value". Set `good: "down"` for measures where a fall
is good news, such as costs or churn.

**Scatter**
```json
{"type": "scatter", "title": "Bigger discounts didn't buy more volume", "subtitle": "Per store, 2026",
 "x_label": "Average discount (%)", "y_label": "Units sold", "x_format": {"unit": "percent"},
 "points": [{"x": 2, "y": 120}, {"x": 12, "y": 130, "label": "Store 14"}, {"x": 15, "y": 115}],
 "trendline": true}
```

## Before you call the tool

- Is the title a takeaway sentence, and does the chart prove it at a glance?
- Is the form the simplest one that shows the message?
- Is the item the message is about emphasized, and everything else quieter?
- Are the numbers computed, not estimated, and formatted with units?
- Is the source named?
