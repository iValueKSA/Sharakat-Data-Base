# Sharakat dashboard theme: Excel and PowerPoint colours

Same palette as [dashboard-theme.md](dashboard-theme.md). Every hex value comes from the platform code (see the sources in that brief). Hex and RGB are the same colour; use whichever your Excel/PowerPoint dialog asks for.

## Applying the theme

Excel: **Page Layout > Colors > Customize Colors**, then enter each slot below (Hex or RGB). Save it as a named colour set (for example "Sharakat Dark") so it can be reused. PowerPoint: **Design > Variants > Colors > Customize Colors**, same slots.

The theme is dark, so the background slots are inverted on purpose: Excel uses "Light 1" as the default cell background and "Dark 1" as the default text colour. Set Light 1 to the page colour and Dark 1 to the text colour.

## Theme colour slots

| Slot in Excel / PowerPoint | Role | Hex | RGB | Source |
|---|---|---|---|---|
| Dark 1 | Default text | #F8FAFC | 248, 250, 252 | `--ui-text` |
| Light 1 | Default background (page) | #0F1224 | 15, 18, 36 | `--ui-bg` |
| Dark 2 | Secondary text | #C5CDDB | 197, 205, 219 | `--ui-muted` |
| Light 2 | Card / panel fill | #171A30 | 23, 26, 48 | `--ui-card` |
| Accent 1 | Chart series 1 (gold ochre) | #D8AD4A | 216, 173, 74 | `VO_SLICE_COLORS[0]` |
| Accent 2 | Chart series 2 (sector teal) | #378AA4 | 55, 138, 164 | `VO_SLICE_COLORS[1]`, `--sector-accent` |
| Accent 3 | Chart series 3 (blue) | #6C8FF0 | 108, 143, 240 | `VO_SLICE_COLORS[2]` |
| Accent 4 | Chart series 4 (violet) | #B58AE0 | 181, 138, 224 | `VO_SLICE_COLORS[3]` |
| Accent 5 | Chart series 5 (green) | #5FB58B | 95, 181, 139 | `VO_SLICE_COLORS[4]` |
| Accent 6 | Chart series 6 (slate) | #94A3B8 | 148, 163, 184 | `VO_SLICE_COLORS[5]` |
| Hyperlink | Links | #A5B4FC | 165, 180, 252 | `--ui-indigo-text` |
| Followed hyperlink | Visited links | not defined in the platform | | see note |

Note on "Followed hyperlink": the platform defines no visited-link colour. If you need one, pick it yourself (for example Accent 6, #94A3B8) and do not treat it as a platform value.

## Colours that are not theme slots (apply per object)

| Use | Hex | RGB | Source |
|---|---|---|---|
| Brand gold (borders, overview numbers) | #D4B07A | 212, 176, 122 | `--brand-gold` / `--ahda-gold` |
| UI amber (KPI numbers, warnings) | #FBBF24 | 251, 191, 36 | `--ui-amber` |
| Success | #34D399 | 52, 211, 153 | `--ui-emerald` |
| Info / focus | #22D3EE | 34, 211, 238 | `--ui-cyan` |
| Danger text | #FDA4AF | 253, 164, 175 | `--ahda-red-rice` |
| Critical | #E879F9 | 232, 121, 249 | `--ui-fuchsia` |
| Opportunity type: investment | #4A9FD8 | 74, 159, 216 | `--type-investment` |
| Opportunity type: temporary rental | #E3C98A | 227, 201, 138 | `--type-temporary-rental` |
| Opportunity type: missing type | #8A94A6 | 138, 148, 166 | `--type-missing` |
| Raised card / KPI tile | #1E2238 | 30, 34, 56 | `--ui-raised` |
| Hover | #262A44 | 38, 42, 68 | `--ui-hover` |
| Sidebar | #0B0D1C | 11, 13, 28 | `--ui-sidebar` |
| Border / divider | rgba(148, 163, 184, .16) | no solid RGB given in the platform; Excel borders take a solid colour | `--ui-line` |

The border is defined only as a translucent colour in the platform. Excel and PowerPoint borders take a solid colour, so the platform defines no solid equivalent; pick one yourself if you need it.

## Chart rules that carry over

- Donuts: at most six slices. Series in the order Accent 1 to Accent 6.
- The same category keeps the same colour in every chart. Opportunity types always use the three type colours, never the accents.
- Do not use gradients, 3D effects or neon inside charts.
- Totals in a chart must equal the KPI tile they support.
