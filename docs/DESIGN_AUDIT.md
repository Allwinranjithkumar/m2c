# Interface design audit

Every screen was reviewed in the browser against the prohibited patterns in the brief. Some items
were also checked with source searches over `frontend/src`: `uppercase`, `tracking-`, `italic`,
`shadow`, `gradient`, `blur`, `animate-`, `rounded-lg` and larger, arrow characters, and the words
"quiet" and "real". The searches now return nothing, and every remaining finding is explained below.

Screens reviewed: Landing, Dashboard (which absorbed the former Projects page), New conversion, Project overview, MATLAB analysis, Code
generation, Code comparison, Test cases, Validation, Optimization, Reports and Settings.

## Visual system

- **Colour:** white page, cool-grey panels (`#f5f7f9`), one accent (`#1c4f8f`) for primary actions and
  links. Pass, fail and warning colours are used only for status.
- **Type:** IBM Plex Sans and IBM Plex Mono, bundled locally; numbers use tabular figures.
- **Shape:** 4 px corner radius throughout (`rounded`); one `rounded-sm` on a small badge. No shadows,
  gradients, glass effects or blur.
- **Structure:** sections divided by headings and rules, not cards. Data in tables.
- **Status:** text badges ("Numerically validated", "Executed, not validated"), not coloured dots.

## Prohibited patterns

| # | Pattern | Result | Notes |
|---|---|---|---|
| 1 | Arrows on every button | Absent | Buttons carry text only. Two arrow characters in data text were replaced with words ("maps to", "before, after"). |
| 2 | Decorative dots | Absent | |
| 3 | Overused eyebrows | Fixed | The sidebar label "PROJECT" (uppercase, tracked) became "Current project" in sentence case. No other eyebrows. |
| 4 | Cream backgrounds | Absent | Page is `#ffffff`, panels cool grey |
| 5 | Random italics | Absent | No `italic` anywhere |
| 6 | Sparkle icons | Absent | The AI feature is labelled "AI notes", with no icon |
| 7 | Everything in cards | Absent | Sections are separated by headings and rules; the only bordered boxes are editors, logs and tables |
| 8 | The word "quiet" | Absent | |
| 9 | Excessive numbered sections | Absent | The landing page's pipeline is a table of stages, not numbered blocks |
| 10 | Pulsing green dots | Absent | Job state is a text badge ("Running", "Finished") with elapsed seconds |
| 11 | Blurry glows | Absent | |
| 12 | Instrument Serif | Absent | IBM Plex only |
| 13 | Decorative coloured left borders | Absent | Notices use a full 1 px border in their tone colour |
| 14 | Three icon cards in a row | Absent | |
| 15 | Pills above headlines | Absent | Page headers are a title and a subtitle |
| 16 | The word "real" | Fixed | "Real double, single, ..." became "Non-complex double, single, ..." on the landing page and in the report limitations |
| 17 | Made-up statistics | Absent | All figures come from the API: counts from the database, versions from the worker, results from stored runs. The landing page FIR excerpt is the generator's current output (updated when index arithmetic changed). |
| 18 | Excessive two-word sentences | Absent | Empty states use full sentences ("No validation runs yet."). The one two-word message is "Saved." after saving settings. |
| 19 | Section fade-ins | Absent | No animation classes or transitions on page sections |
| 20 | Dithering or grain | Absent | |

## Other rules from the brief

| Rule | Result |
|---|---|
| No generic template, gradients, glassmorphism, shadows, oversized rounded cards, emojis | Met |
| No fake charts or placeholder statistics | Met. The only graphic is the analysis call graph, drawn as SVG from the stored dependency graph. Empty states say that nothing has run yet. |
| Monaco editors for code | Used for sources, generated C, comparison and diffs. Bundled locally, with no CDN. |
| Unknown states are not shown as negative | Fixed. While the environment check is loading, reference engines show "(checking)" instead of "(not available)", and the missing-reference warning waits for the check. |
