# Sharakat / رصد dashboard theme: brief for any agent or tool

Paste this whole file into another AI agent, a design tool, or a brief for a developer when you want a new dashboard to look like the Sharakat platform. Every value comes from the platform code. Where the code does not define something, this brief says so and does not invent a value.

Files in this kit:
- `dashboard-theme.md` (this file): the brief.
- `dashboard-theme.css`: the same tokens as CSS variables, usable in any HTML page.
- `powerbi-theme.json`: a Power BI report theme.
- `excel-colors.md`: the palette as Excel/PowerPoint theme colour slots.
- `dashboard-theme-sample.html`: a one-page sample you can open in a browser.

---

## 1. Identity

- Arabic-first, right-to-left (`direction: rtl`). The page, the sidebar (on the right) and every chart read from the right.
- Dark: near-black navy surfaces with a slight blue tint, not pure black. White-ish text.
- Brand accent: AHDA gold (`#D4B07A`), used sparingly. The UI also uses a brighter amber (`#FBBF24`) for KPI numbers and warnings.
- Calm, premium data-dashboard style: flat cards with thin borders, soft shadows, no neon glow, no 3D, no decorative gradients inside charts.
- Font: "Ahda Text" (bundled with the platform, regular 400 and bold 700), with the fallback stack `Tahoma, Arial, sans-serif`. If your tool cannot load Ahda Text, use the fallback stack.

Source: `app/static/styles.css` (font-face, body `direction: rtl`), `app/static/ui-theme.css` (the dark theme; loaded after `styles.css`, so its values win).

---

## 2. Palette

Hex values are exact. "Source" is the variable or constant in the platform code.

### 2.1 Surfaces and text

| Name | Hex | Role | Source |
|---|---|---|---|
| Page background | `#0F1224` | Whole page; the base of every surface | `--ui-bg` |
| Sidebar | `#0B0D1C` | Sidebar, recessed below the page | `--ui-sidebar` |
| Card | `#171A30` | Standard card and panel (the panel gradient runs from `rgba(17,20,34,.98)` to the page colour, which is close to this) | `--ui-card` |
| Raised card | `#1E2238` | KPI tiles, inner cards, inputs, chips | `--ui-raised` |
| Hover | `#262A44` | Hover state of a surface | `--ui-hover` |
| Border and divider | `rgba(148,163,184,.16)` | Card borders, row dividers | `--ui-line` |
| Primary text | `#F8FAFC` | Titles, values | `--ui-text` |
| Secondary text | `#C5CDDB` | Labels, descriptions | `--ui-muted` |
| Muted text | `#AEB7C8` | Captions, metadata, the smallest text | `--ui-dim` |
| Link text | `#A5B4FC` | Small links, card kickers | `--ui-indigo-text` |
| Inactive nav text | `#BDC5D3` | Sidebar items not selected | hard value in `ui-theme.css` |

### 2.2 Gold and CTA

| Name | Hex | Role | Source |
|---|---|---|---|
| AHDA gold (brand) | `#D4B07A` | Gold borders, overview numbers, the one brand gold | `--brand-gold` (`brand-tokens.css`) |
| UI amber | `#FBBF24` | KPI numbers, warnings, eyebrow dot, nav badge | `--ui-amber` |
| Gold CTA, gradient start | `#FBBF24` | Primary gold button (`.button-gold`, gradient 120deg) | `ui-theme.css` |
| Gold CTA, gradient end | `#D99C20` | Same gradient | `ui-theme.css` |
| Text on gold CTA | `#211808` | Label on the gold button | `ui-theme.css` |
| Brand Depth | `#124E5C` | Dark button fill (`.button-dark`), brand teal | `--brand-depth` |

Two different golds exist in the code: `#D4B07A` (brand, used by the overview and `--ahda-gold`) and `#FBBF24` (UI amber). Use `#D4B07A` for brand moments and `#FBBF24` for numbers and warnings, as the platform does.

### 2.3 Status

| Name | Hex | Role | Source |
|---|---|---|---|
| Success | `#34D399` | Success text and dots | `--ui-emerald` |
| Warning | `#FBBF24` | Warning text and dots | `--ui-amber` |
| Danger text | `#FDA4AF` | Danger text | `--ahda-red-rice` |
| Danger tint | `rgba(248,113,113,.12)` | Danger background | `--color-danger-soft` |
| Critical | `#E879F9` | Critical state (rare) | `--ui-fuchsia` |
| Info | `#22D3EE` | Info text, focus ring, nav icons | `--ui-cyan` |

There is no separate solid "danger" fill in the dark theme; use the danger text colour on the tint.

### 2.4 Opportunity types (one colour per type, everywhere)

| Type | Hex | Source |
|---|---|---|
| Investment | `#4A9FD8` | `--type-investment` (`brand-tokens.css`) |
| Temporary rental | `#E3C98A` | `--type-temporary-rental` |
| Missing type | `#8A94A6` | `--type-missing` |

Note: `ui-theme.css` also contains older rules for the same three types using amber `#FBBF24`, cyan `#22D3EE` and `#AEB7C8`. The overview's donut and legend code (`app.js` `TYPE_COLOR`) uses the `--type-*` values above, so the brand-token values are the ones to use.

### 2.5 Sector accent

| Name | Hex | Role | Source |
|---|---|---|---|
| Sector accent | `#378AA4` | Sector tiles and sector bars only. Never a type colour | `--sector-accent` (`brand-tokens.css`) |

### 2.6 Categorical chart palette (in order)

Use these six in this order for categories in a chart. Source: `app/static/app.js`, `VO_SLICE_COLORS`.

| Order | Name | Hex |
|---|---|---|
| 1 | Gold ochre | `#D8AD4A` |
| 2 | Sector teal | `#378AA4` |
| 3 | Blue | `#6C8FF0` |
| 4 | Violet | `#B58AE0` |
| 5 | Green | `#5FB58B` |
| 6 | Slate | `#94A3B8` |

The platform's donut takes at most six slices. The code comment says small slices are merged into "أخرى" on the server; the platform does not define a percentage threshold for that merge (see section 9).

A second, longer status palette exists: `data-dashboard.js`, `STATUS_PALETTE` (12 colours: `#378aa4, #006e61, #9b7a5a, #989899, #d1cbbd, #ac1f25, #c39853, #124e5c, #64a08d, #536461, #7b6b8d, #a66b56`). It was written for the light theme. It is used for status groups and is not overridden by the dark theme. Prefer the six colours above for new dashboards.

### 2.7 Radius, shadow, focus

| Token | Value | Source |
|---|---|---|
| Card radius (panels) | 18px | `--radius-card` |
| Card radius (overview cards, KPI tiles) | 16px | `.vo-card-block`, `.vo-kpi` |
| Control radius | 11px | `--radius-control` |
| Card shadow | `0 18px 48px rgba(0,0,0,.22)` | `--shadow-card` |
| Float shadow | `0 28px 80px rgba(0,0,0,.46)` | `--shadow-float` |
| Focus ring | 2px solid `#22D3EE`, offset 3px | `ui-theme.css` (`:focus-visible`) |

### 2.8 Map colours (hero map only, not for dashboards)

Source: `app/static/geo-map.js`, `PALETTE`. These belong to the hero map plate and should not be used on ordinary dashboards.

| Name | Hex |
|---|---|
| Gold | `#D4B07A` |
| Gold soft | `#E3C98A` |
| Investment | `#4A9FD8` |
| Teal | `#2FF0E2` |
| Teal deep | `#28E0D6` |
| Plate top | `#0E1C29` |
| Plate wall | `#15404A` |
| Plate deep | `#09121B` |
| Survey | `#5FA9B4` |
| Ink | `#0B1420` |
| Text | `#EAFDFC` |

---

## 3. Typography

Font family: `"Ahda Text", Tahoma, Arial, sans-serif` (`--font-family-primary` in `styles.css`). Weights used: 400 and 700. The platform loads only these two faces.

| Role | Size | Source token |
|---|---|---|
| Page title | 32px | `--fs-display` |
| Section title | 24px | `--fs-title` |
| Card title | 18px | `--fs-card` |
| Lead text | 20px | `--fs-lead` |
| Sidebar menu | 17px | `--fs-nav` |
| Body and table | 16px | `--fs-body` |
| Labels, secondary | 16px | `--fs-label` |
| Captions, badges, footnotes | 14px | `--fs-caption` |
| KPI number | 40px | `--fs-kpi` |

- Body text: 16px. Nothing for reading text below 14px.
- Line height: 1.6 for body (`--lh-body`). The comment in `ui-theme.css` says 1.7 for Arabic; the token value is 1.6, so use 1.6.
- KPI numbers: bold, tabular figures (`font-variant-numeric: tabular-nums`), line height 1.1.
- Numbers in tables and bars: tabular figures so columns align.
- Arabic digits: the platform formats with Latin digits in some places (`en-US-u-nu-latn`). Pick one convention for the whole dashboard.

---

## 4. Layout

- Grid order: KPI row, then charts, then detail (table or list).
- KPI row (`.vo-kpis`): 4 columns above 900px, 2 columns at 900px and below (this is the platform rule, so 375px also gets 2 columns). Gap 14px.
- Charts (`.vo-dash`): 3 columns above 900px (a chart may span 2 with `.vo-span-2`), 1 column at 900px and below. Gap 16px.
- Overview counters (`.vo-counters`): 2 columns, 4 columns from 680px. Gap 10px.
- Card padding: 18px for chart cards (`.vo-card-block`), 16px for KPI tiles and cards (`.vo-kpi`, `.vs-card`), 12px for small tiles and chips.
- Inner gaps: 16px between chart blocks (`.vo-dash`), 10px between counters (`.vo-counters`), 8px in legends.
- Breakpoints in the code: 680px (counters), 900px (overview grids, `ui-theme.css`), 920px (`styles.css` metric grid), 1100px (source cards), 390px (`data-dashboard.css`). No separate 375px rule exists; 375px uses the 900px-and-below layout.
- Spacing scale: the platform has no spacing token scale. Values in use: 4, 6, 8, 10, 12, 14, 16, 18, 20, 24px. Use these; do not invent others.
- Borders: 1px solid `rgba(148,163,184,.16)` on every card. No thick borders except the gold start border on a gold-accented tile (5px).
- Shadow: only the card shadow above. Do not stack shadows.
- Motion: cards rise 6px and fade in over .45s, only when the user has not asked for reduced motion.

---

## 5. Chart rules

Code-backed rules are marked [code]. Rules marked [owner] are the owner's rules for this kit; the platform does not enforce them in code.

1. [code] Bars are proportional: a bar's width is its value divided by the largest value in its group, times 100%. Zero, missing and negative values give 0%. Rounded to 2 decimals. Source: `app/static/bar-helper.js`.
2. [code] Bars are right-anchored (RTL): the track uses `direction: rtl; justify-content: flex-start`, so the fill grows from the right edge towards the left. Minimum visible fill 4px.
3. [code] Bar track height: 12px for the overview, 8px for the source list. Radius 6px and 4px.
4. [code] Donuts: at most six slices. Slices come from the server already grouped.
5. [owner] Donut slices under 3% are merged into "أخرى". The platform does not define this threshold in code (see section 9).
6. [code] One colour per category, used the same way in every chart and map. Opportunity types always use the three type colours, never an accent.
7. [owner] Totals on a chart must equal the KPI tile they support.
8. [owner] No number shown twice with different values on one screen.
9. [owner] Show value and percentage together on donut and bar labels.
10. [owner] Every chart has a legend or direct labels. The overview legend shows a colour dot and a value per row.
11. [owner] No neon glow, no 3D, no gradients inside charts. Cards and the page background can have the subtle radial glow shown in the sample.
12. [code] A chart with a grouped "other" bucket puts it last. The platform's rows "أنواع أخرى" and "قطاعات أخرى" are always the last row (`app/asset_display.py`, `data-dashboard.js`).

---

## 6. Accessibility

Contrast ratios measured with WCAG 2.x against the surfaces (computed from the hex values in this brief).

Text on card `#171A30` (requirement 4.5:1):

| Pair | Ratio | Pass |
|---|---|---|
| Primary text `#F8FAFC` | 16.36:1 | yes |
| Secondary text `#C5CDDB` | 10.70:1 | yes |
| Muted text `#AEB7C8` | 8.48:1 | yes |
| Link text `#A5B4FC` | 8.59:1 | yes |
| AHDA gold `#D4B07A` | 8.39:1 | yes |
| UI amber `#FBBF24` | 10.25:1 | yes |
| Success `#34D399` | 8.90:1 | yes |
| Info `#22D3EE` | 9.47:1 | yes |
| Danger text `#FDA4AF` | 9.05:1 | yes |
| Critical `#E879F9` | 6.96:1 | yes |
| Gold CTA text `#211808` on `#FBBF24` | 10.49:1 | yes |

Also on the raised card `#1E2238` and hover `#262A44`, primary text is 14.97:1 and 13.41:1; secondary text is 9.79:1 and 8.77:1.

Graphics on card `#171A30` (requirement 3:1):

| Pair | Ratio | Pass |
|---|---|---|
| Chart 1 `#D8AD4A` | 8.15:1 | yes |
| Chart 2 `#378AA4` (also sector accent) | 4.35:1 | yes |
| Chart 3 `#6C8FF0` | 5.56:1 | yes |
| Chart 4 `#B58AE0` | 6.26:1 | yes |
| Chart 5 `#5FB58B` | 6.90:1 | yes |
| Chart 6 `#94A3B8` | 6.68:1 | yes |
| Investment `#4A9FD8` | 5.90:1 | yes |
| Temporary rental `#E3C98A` | 10.59:1 | yes |
| Missing type `#8A94A6` | 5.60:1 | yes |

Rules:
- Text: at least 4.5:1 on every surface. Every text token in the palette passes.
- Graphics and chart segments: at least 3:1 on the card. Every chart colour above passes.
- Do not use colour alone to show meaning. Add a label, a value or a pattern.
- Focus: the 2px cyan outline, offset 3px, on every interactive element.
- Motion: respect `prefers-reduced-motion: reduce`. The sample and `dashboard-theme.css` turn animations and transitions off.
- Mobile-first: design at 375px first. KPI tiles in 2 columns, charts in one full-width column, and tables scroll horizontally inside their card (this last part is guidance for the kit, not a platform rule).
- Arabic line height 1.6; avoid text under 14px.

---

## 7. Do and Don't

Do:
- Use the dark surfaces in order: page, card, raised.
- Use one colour per category across every chart and map.
- Keep totals equal to their KPIs.
- Label every value; show the percentage next to the value on donuts.
- Right-align the bar start; grow bars leftwards.
- Use Ahda Text with the fallback stack.
- Use 16px for body, 14px as the smallest text.

Don't:
- Don't use neon, glow on chart bars, 3D, or gradients inside charts.
- Don't show more than six donut slices.
- Don't use the sector teal for an opportunity type.
- Don't use pure black or pure white backgrounds.
- Don't use 10px or 11px text (the platform's own SVG labels break this rule; do not copy them).
- Don't invent spacing, colours or sizes outside the lists above.

---

## 8. Using the kit in other tools

- Plain HTML or any web page: `dashboard-theme.css`, then the sample `dashboard-theme-sample.html` shows the components.
- Power BI: `powerbi-theme.json` (import via View > Themes > Browse for themes). Limits are listed in `powerbi-theme.json` notes below.
- Excel and PowerPoint: `excel-colors.md` (theme colour slots).

Power BI limits:
- Power BI reads only fonts installed on the viewer's computer. Ahda Text is not installed by default; the theme uses Tahoma. Install Ahda Text on each viewer's machine and change `fontFace` to "Ahda Text" to match the platform.
- Power BI does not support a full RTL layout the way the web platform does. Right-to-left order for Arabic text inside visuals depends on Power BI's own text rendering; check it.
- Power BI cannot draw the gradients and glow of the web platform; the theme uses flat colours.
- The theme file does not control bar anchoring or bar width rules. Set the bar direction and the zero baseline in each visual yourself, using the rules in section 5.

---

## 9. Not defined in the code, and conflicts found

Values not found in the code (the kit does not invent them):
- A donut threshold for merging small slices into "أخرى" (the owner rule says 3%; no such number exists in `app/`). The only merge rule found is "at most six slices, small ones merged on the server".
- A spacing scale token. The values in section 4 are the values in use, not a defined scale.
- A visited-link colour.
- A solid colour for the border `rgba(148,163,184,.16)`. The platform defines only the translucent value.
- A separate solid "danger" fill for the dark theme.
- A 375px breakpoint. Single column is the base behaviour.
- A bold weight above 700. The overview numbers use weight 800, but only 400 and 700 faces are loaded, so the browser shows 700.

Conflicts in the code (decide which one you follow):
1. Two golds: `#D4B07A` (brand) and `#FBBF24` (UI amber). Both are used on the dark theme.
2. Opportunity-type colours: `brand-tokens.css` (`#4A9FD8`, `#E3C98A`, `#8A94A6`) against older rules in `ui-theme.css` (amber, cyan, slate). The brief uses the brand tokens.
3. Font sizes: the `ui-theme.css` header comment says card titles are 20px and body 18px; the tokens say card 18px and body 16px. The tokens are what the code uses, so this brief uses the tokens.
4. Line height: comment says 1.7 for Arabic; the token is 1.6. This brief uses 1.6.
5. `styles.css` `:root` is a light palette (teal `#124E5C` depth, `#C39853` gold, white cards). The dark theme in `ui-theme.css` overrides it. This brief uses only the dark theme. If you see light values in a platform screen, that screen did not load the dark theme.
6. Below 14px: `data-dashboard.css` uses 10px and 11px for SVG chart labels, and `styles.css` uses 9px for source logos. This brief says 14px is the smallest reading text; those labels are exceptions in the platform, not a model to copy.

---

## 10. Quick reference: CSS variables

The full set is in `dashboard-theme.css`. Core names:

```
--ui-bg #0F1224 | --ui-sidebar #0B0D1C | --ui-card #171A30 | --ui-raised #1E2238 | --ui-hover #262A44
--ui-line rgba(148,163,184,.16)
--ui-text #F8FAFC | --ui-muted #C5CDDB | --ui-dim #AEB7C8
--brand-gold #D4B07A | --ui-amber #FBBF24 | --brand-depth #124E5C
--ui-emerald #34D399 | --ahda-red-rice #FDA4AF | --ui-cyan #22D3EE
--type-investment #4A9FD8 | --type-temporary-rental #E3C98A | --type-missing #8A94A6
--sector-accent #378AA4
--chart-1 #D8AD4A | --chart-2 #378AA4 | --chart-3 #6C8FF0 | --chart-4 #B58AE0 | --chart-5 #5FB58B | --chart-6 #94A3B8
```
