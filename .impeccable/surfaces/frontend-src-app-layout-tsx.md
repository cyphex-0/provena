---
version: 1
slug: "frontend-src-app-layout-tsx"
primary_target: "frontend/src/app/layout.tsx"
related_targets: ["frontend/src/app/globals.css","frontend/src/components/ui"]
---

# Provena — Workbench Design System Surface Brief

- **Scope:** `frontend/src/app/layout.tsx`, `frontend/src/app/globals.css`, `frontend/src/components/ui` (design tokens, bilingual typography, CSP nonce proxy, and accessible UI primitives; Screens 1–6 follow in `P22`–`P29`).
- **Mode:** `operate` (code-led by contract; `buildPath: code`).
- **Audience & Job:** Banking compliance officers, legal auditors, engineers, financial analysts, and interviewers cross-checking mixed EN/BN scanned-and-digital documents, verifying page-level citations, detecting dated amendments or contradictions, and benchmarking retrieval and abstention accuracy.
- **Physical Scene:** Bright daylight office desks comparing white scanned PDFs and dense tables side by side against extracted claims (light polarity default), with a calibrated low-glare dark polarity for late-night engineering review.
- **Constraints:** `Geist` + `Noto_Sans_Bengali` + `JetBrains_Mono` (strictly for codes like `BRPD-14`, trace IDs, measurements, JSON/code) via `next/font/google`; Tailwind v4 OKLCH semantic tokens; single-declaration elevation (`border` or offset `shadow`, never both); zero nested cards, zero `border-l-4` stripes, zero eyebrow kickers, zero emoji glyphs; WCAG 2.1 AA contrast (`>=4.5:1`); `DESIGN.md` deferred to `P29`.
- **Open Decisions:** Final logo SVG, tagline, and custom domain remain undecided; `DESIGN.md` and visual finish review complete in `P29`.

## Direction contract

- **THESIS:** Provena owns the calm authority of an Admiralty Notice-to-Mariners Folio — every claim carries verifiable coordinates, dated correction notices, and sounding reliability badges — refusing the generic dark/neon AI chat wrapper and washed-out single-accent SaaS grey.
- **OWN-WORLD:** Pale cool chart-paper ground, committed deep maritime-slate/navy navigation rail (with matching low-glare dark slate-bridge polarity), hairline-divided work areas declared once via borders, mineral/signal verification statuses (`High` emerald, `Medium`/Low-OCR amber, `Not Found` slate, `Conflict/Update` orange-amber, `Unresolved` crimson, `Cross-Checked` teal-indigo), `Geist` + `Noto_Sans_Bengali` paired with `JetBrains_Mono` strictly for codes and `tabular-nums` data, raised with single-rail trace registration (`operate-c-emission-line-rail`), zero-waste dense hairline tables (`japanese-high-density-web`), right-aligned tabular budgets (`vernacular-ephemera-cassette-j-card`), duration-proportional trace bars (`notation-diagram-systems-labanotation`), and decisive active-item commitment (`pop-culture-shelf-character-goods-catalog`).
- **STORY:** An evaluator or practitioner understands immediately that Provena treats documents as dated primary charts, trusts claims only through clickable verified coordinates and conflict alerts, inspects low-reliability OCR warnings and abstentions plainly, and benchmarks quality quantitatively before acting.
- **FIRST VIEWPORT:** Standard Operate workbench shell first (committed navy/slate rail left for workspace switcher, primary nav, and history; calm chart-paper main pane with crisp scope/filter bar, structured analytical stream or data table, and hairline-docked Inspector rail right for Source coordinates and proportional single-rail Decision Trace), with coordinate citation pills and signal status badges serving as the signature move rather than any literal map or instrument costume.
- **FORM:** Candidate 7 (`Notice-to-Mariners Folio`) — position 7 of 7 ordered grounded candidates (with `rw-centre-rail-reference-setting` weighed competitive and 4 declined challengers donating the named raises above), `seed:edd7954224096cff`.
- **FINISH:** "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"
