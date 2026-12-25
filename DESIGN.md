---
name: Provena
description: Provider-agnostic document intelligence workbench grounded in verifiable coordinates, bilingual precision, and measured benchmarks.
colors:
  chart-paper-ground: "oklch(0.988 0.004 220)"
  chart-paper-surface: "oklch(1 0 0)"
  chart-paper-subtle: "oklch(0.962 0.007 228)"
  deep-admiralty-blue: "oklch(0.365 0.088 242)"
  deep-admiralty-foreground: "oklch(0.985 0.004 220)"
  maritime-slate-rail: "oklch(0.235 0.036 242)"
  maritime-slate-rail-accent: "oklch(0.315 0.044 240)"
  maritime-slate-rail-border: "oklch(0.325 0.036 240)"
  maritime-slate-rail-fg: "oklch(0.945 0.01 225)"
  maritime-slate-rail-muted: "oklch(0.755 0.022 232)"
  ink-primary: "oklch(0.205 0.028 242)"
  ink-muted: "oklch(0.47 0.024 236)"
  hairline-border: "oklch(0.885 0.012 230)"
  hairline-border-strong: "oklch(0.775 0.018 232)"
  input-border: "oklch(0.84 0.014 230)"
  focus-ring: "oklch(0.455 0.115 236)"
  sounding-emerald-fg: "oklch(0.355 0.095 160)"
  sounding-emerald-bg: "oklch(0.958 0.026 160)"
  sounding-emerald-border: "oklch(0.815 0.068 160)"
  caution-amber-fg: "oklch(0.39 0.105 70)"
  caution-amber-bg: "oklch(0.962 0.036 88)"
  caution-amber-border: "oklch(0.825 0.09 84)"
  uncharted-slate-fg: "oklch(0.375 0.024 238)"
  uncharted-slate-bg: "oklch(0.946 0.008 236)"
  uncharted-slate-border: "oklch(0.818 0.014 236)"
  notice-ochre-fg: "oklch(0.395 0.125 44)"
  notice-ochre-bg: "oklch(0.958 0.034 55)"
  notice-ochre-border: "oklch(0.812 0.092 52)"
  contradiction-crimson-fg: "oklch(0.415 0.155 24)"
  contradiction-crimson-bg: "oklch(0.955 0.028 24)"
  contradiction-crimson-border: "oklch(0.815 0.082 24)"
  crosscheck-steel-fg: "oklch(0.34 0.105 232)"
  crosscheck-steel-bg: "oklch(0.948 0.028 228)"
  crosscheck-steel-border: "oklch(0.798 0.072 228)"
typography:
  display:
    fontFamily: "Geist, Noto Sans Bengali, system-ui, -apple-system, sans-serif"
    fontSize: "2.25rem"
    fontWeight: 600
    lineHeight: 1.15
    letterSpacing: "-0.025em"
  headline:
    fontFamily: "Geist, Noto Sans Bengali, system-ui, -apple-system, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "-0.02em"
  title:
    fontFamily: "Geist, Noto Sans Bengali, system-ui, -apple-system, sans-serif"
    fontSize: "1rem"
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: "-0.015em"
  body:
    fontFamily: "Geist, Noto Sans Bengali, system-ui, -apple-system, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0em"
  label:
    fontFamily: "Geist, Noto Sans Bengali, system-ui, -apple-system, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 500
    lineHeight: 1.35
    letterSpacing: "0em"
  mono:
    fontFamily: "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace"
    fontSize: "0.75rem"
    fontWeight: 500
    lineHeight: 1.4
    fontFeature: "'tnum' 1, 'lnum' 1"
rounded:
  sm: "6px"
  md: "8px"
  lg: "10px"
  xl: "12px"
  2xl: "16px"
  pill: "9999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  base: "16px"
  lg: "20px"
  xl: "24px"
  2xl: "32px"
components:
  button-primary:
    backgroundColor: "{colors.deep-admiralty-blue}"
    textColor: "{colors.deep-admiralty-foreground}"
    rounded: "{rounded.md}"
    padding: "8px 14px"
    height: "36px"
  button-outline:
    backgroundColor: "{colors.chart-paper-surface}"
    textColor: "{colors.ink-primary}"
    rounded: "{rounded.md}"
    padding: "8px 14px"
    height: "36px"
  badge-high:
    backgroundColor: "{colors.sounding-emerald-bg}"
    textColor: "{colors.sounding-emerald-fg}"
    rounded: "{rounded.pill}"
    padding: "2px 10px"
  citation-pill:
    backgroundColor: "{colors.crosscheck-steel-bg}"
    textColor: "{colors.crosscheck-steel-fg}"
    rounded: "{rounded.pill}"
    padding: "2px 8px"
  card-default:
    backgroundColor: "{colors.chart-paper-surface}"
    textColor: "{colors.ink-primary}"
    rounded: "{rounded.xl}"
    padding: "20px"
  input-default:
    backgroundColor: "{colors.chart-paper-surface}"
    textColor: "{colors.ink-primary}"
    rounded: "{rounded.md}"
    padding: "4px 12px"
    height: "36px"
  nav-item-active:
    backgroundColor: "{colors.maritime-slate-rail-accent}"
    textColor: "{colors.maritime-slate-rail-fg}"
    rounded: "{rounded.md}"
    padding: "0px 10px"
    height: "36px"
---

# Design System: Provena

## Overview

**Creative North Star: "Notice-to-Mariners Folio"**

Provena approaches document intelligence with the calm authority of an Admiralty Notice-to-Mariners Folio. Every factual claim carries verifiable page coordinates, dated correction notices, and explicit reliability badges—never hiding uncertainty behind fluent prose or theatrical chat chrome. Because practitioners compare white scanned banking circulars, contracts, and bilingual notices side by side against extracted claims in bright daylight offices, the default polarity is cool chart-paper light anchored by a committed deep maritime-slate navigation rail.

A calibrated low-glare dark slate-bridge polarity mirrors the same hue discipline for extended engineering review. The system firmly rejects generic dark-neon AI wrappers, washed-out single-accent grey SaaS templates, decorative glassmorphism, one-sided colored stripes on rounded boxes, eyebrow kickers above headings, nested cards, and emoji standing in for crisp monochrome icons.

**Key Characteristics:**
- Cool chart-paper ground (`oklch(0.988 0.004 220)`) anchored by a deep maritime-slate navigation rail (`oklch(0.235 0.036 242)`).
- Mineral and signal verification tones reserved strictly for confidence, conflict, cross-checking, OCR warnings, and abstention states.
- Seamless bilingual English and Bengali typography (`Geist` paired with `Noto Sans Bengali`), reserving `JetBrains Mono` strictly for codes, identifiers, JSON, and tabular measurements.
- Flat, single-declaration hairline elevation on workspace panes and cards; soft offset ambient shadows appear exclusively on transient overlays.
- Dense, zero-waste analytical tables, inline coordinate citation pills, and duration-proportional single-rail Decision Trace timelines.

## Colors

The palette pairs restrained maritime slate-blue neutrals with six high-contrast semantic signal families engineered for WCAG 2.1 AA legibility in both light and dark modes (`globals.css`).

### Primary & Navigation Anchors
- **Deep Admiralty Blue** (`oklch(0.365 0.088 242)` light / `oklch(0.71 0.105 224)` dark): Primary actions, active selections, checked switches/checkboxes, and primary chart series.
- **Maritime Slate Rail** (`oklch(0.235 0.036 242)` light / `oklch(0.132 0.022 244)` dark): Persistent left navigation rail anchoring workspace switching, routes, and chat history without competing with the pale reading surface.
- **Maritime Slate Rail Accent** (`oklch(0.315 0.044 240)` light / `oklch(0.235 0.032 238)` dark): Active route surface and interactive rail hover backing.

### Neutral Surfaces & Ink
- **Chart Paper Ground** (`oklch(0.988 0.004 220)` light / `oklch(0.165 0.022 242)` dark): Main workspace background behind tables, analytical streams, and split document viewers.
- **Chart Paper Surface** (`oklch(1 0 0)` light / `oklch(0.202 0.024 242)` dark): Cards, inputs, header strip, and table cells.
- **Chart Paper Subtle** (`oklch(0.962 0.007 228)` light / `oklch(0.228 0.024 242)` dark): Table headers, subtle control fills, dirty-row highlights, and inset callout surfaces.
- **Ink Primary** (`oklch(0.205 0.028 242)` light / `oklch(0.935 0.008 226)` dark) and **Ink Muted** (`oklch(0.47 0.024 236)` light / `oklch(0.715 0.018 232)` dark): High-contrast reading text tuned from the cool maritime hue family.
- **Hairline Border** (`oklch(0.885 0.012 230)` light / `oklch(0.305 0.024 240)` dark) and **Hairline Border Strong** (`oklch(0.775 0.018 232)` light / `oklch(0.415 0.028 238)` dark): Structural dividers and hover borders.
- **Focus Ring** (`oklch(0.455 0.115 236)` light / `oklch(0.69 0.115 220)` dark): Keyboard `:focus-visible` indicator and caret tint.

### Semantic Verification & Signal Statuses
- **Sounding Emerald** (`--status-high-*`): `High Confidence` answers, `Connected (Xms)` provider probes, `Ready` documents, and positive A/B accuracy deltas.
- **Caution Amber** (`--status-medium-*`): `Medium Confidence` answers, `Low OCR Confidence` warnings, free-tier logging notices, tight-TPM caps, active cooldown timers, Demo read-only chips, and `Re-index Workspace Required` banners.
- **Uncharted Slate** (`--status-not-found-*`): Honest `Not Found` abstentions, skipped blank pages, and neutral delta readouts.
- **Notice Ochre** (`--status-conflict-*`): Dated amendments and `Update Detected` timeline notices.
- **Contradiction Crimson** (`--status-unresolved-*`): `Unresolved Conflict` banners, destructive actions, failed probes/pages, and negative accuracy deltas.
- **Cross-Check Steel** (`--status-crosscheck-*`): `Cross-Checked across N Docs` badges, verified inline citation pills, system-pool indicators, and unsaved draft markers.

### Data Visualization Series
- Chart series tokens `--chart-1` through `--chart-5` pull directly from Deep Admiralty Blue, slate baseline grey, Sounding Emerald, Caution Amber, and Notice Ochre so Recharts bars remain coherent across light and dark modes.

### Named Rules
**The Earned Signal Rule.** Saturated status colors (Sounding Emerald, Caution Amber, Notice Ochre, Contradiction Crimson, Cross-Check Steel) appear exclusively on verified data states—never as background decoration, section ornament, or marketing accents.
**The Full-Perimeter Warning Rule.** Warnings, conflict notices, low-OCR callouts, and re-index banners always declare a full 4-sided hairline border paired with a tonal tint and leading icon—never a thick one-sided stripe (`border-l-4` or `border-l-2`).

## Typography

**Display / Body / Label Fonts:** `Geist`, `Noto Sans Bengali`, `system-ui`, `-apple-system`, `sans-serif`.  
**Mono Font:** `JetBrains Mono`, `ui-monospace`, `SFMono-Regular`, `Menlo`, `monospace`.  

All three webfonts load via `next/font/google` with `display: "swap"` and CSS variables (`--font-geist`, `--font-bengali`, `--font-jetbrains-mono`) attached on `<html>`. `Geist` delivers crisp neutral grotesk legibility for dense analytical panes; `Noto Sans Bengali` sits directly in `--font-sans` so mixed English and Bengali copy (`বাংলাদেশ ব্যাংক`, `যুক্তাক্ষর`) shares balanced metrics with zero manual switching.

### Hierarchy
- **Display** (`600`, `2.25rem` / `36px`, line-height `1.15`, tracking `-0.025em`): Landing hero headline on `/`.
- **Headline** (`600`, `1.25rem` / `20px`, line-height `1.3`, tracking `-0.02em`, `text-wrap: balance`): Screen `<h1>` titles (`Provider Settings`, `Document Library`, `Eval Dashboard`).
- **Title** (`600`, `1rem` / `16px`, line-height `1.4`, tracking `-0.015em`): Major section `<h2>` and card headers.
- **Body** (`400`, `0.875rem` / `14px`, line-height `1.5`, measure `65–75ch`): Prose, markdown responses, inspector text, and descriptions.
- **Label** (`500`, `0.75rem` / `12px`, line-height `1.35`): Form labels, table headers, badges, action hints, and secondary metadata.
- **Mono / Tabular Data** (`500`, `0.75rem` / `12px`, line-height `1.4`, `tabular-nums lining-nums`): Strictly reserved for exact codes (`BRPD-14`, `ERR_409_IDEMPOTENCY`), masked key previews (`••••last4`), millisecond timings, token counts, costs, percentages, and version tags.

### Named Rules
**The Earned Monospace Rule.** Use `JetBrains Mono` strictly for code tokens, identifiers, model slugs, JSON payloads, masked key previews, and aligned numeric readouts—never as a decorative technical costume on narrative headings or button labels.

## Layout

Provena uses a viewport-locked Operate workbench shell (`h-dvh overflow-hidden`) inside `(workbench)` routes, with a standalone calm landing layout at `/`.

- **Persistent Navigation Rail:** `256px` (`w-64`) expanded, `64px` (`w-16`) collapsed (`Cmd/Ctrl + B`), hidden below `1024px` (`lg`) in favor of an accessible left `Sheet` drawer (`min(19rem, 88vw)`).
- **Top Header Strip:** `52px` (`h-13`) hairline bottom-bordered bar housing sidebar trigger, active route title, workspace name, Demo badge, theme switcher, `Reset / Clear Session`, and optional Sign In button.
- **Three-Pane Analytical Workbench (`/chat`):** Center conversation stream plus collapsible right dual-tab Inspector (`Source Inspector` + `Decision Trace`) transitioning to a `Sheet` drawer on tablet/mobile.
- **Side-by-Side Document Inspector (`/documents/[documentId]`):** Desktop `>= 768px` (`md`) two-column hairline split (`border-r`) pairing zoomable PDF/image preview against un-stitched per-page Markdown; `< 768px` switches to Radix `Tabs` so `pdfjs-dist` never double-mounts.
- **Content Containers:** Centered responsive grids capped at `max-w-6xl` on `/settings` and `/evals`, `max-w-5xl`–`max-w-6xl` on `/documents` and `/`. Provider cards flow `1` column (`375px`), `2` columns (`768px` `md`), and `3` columns (`1280px` `xl`).
- **Breakpoints:** `sm` (`640px`), `md` (`768px`), `lg` (`1024px`), `xl` (`1280px`), `2xl` (`1440px`). Horizontal overflow is held at `<= 1px` across every tested viewport from `375px` to `1440px`.
- **Spacing Rhythm:** Tight `4px–8px` intra-group gaps (badges, icon-label pairs, input+helper), `12px–16px` control separation, `20px` card internal padding, `24px–32px` vertical section separation with generous breathing room above section headings.

## Elevation & Depth

Provena is **flat and hairline-layered** for stationary work surfaces, reserving offset soft shadows exclusively for transient floating layers.

- **Stationary Surfaces (Zero Shadow):** Cards, tables, banners, inspector panes, and the navigation rail declare elevation once via a single `1px` hairline border (`--border` or `--surface-rail-border`)—never combining a border with a wide drop shadow.
- **Overlay Elevation (`--elevation-popover` & `--elevation-overlay`):** Popovers, Select menus, Tooltips, Dialogs, AlertDialogs, Sheets, and Sonner Toasts sit above the plane without an outer border in light mode (switching to a crisp `1px` inset halo in dark mode for edge definition).

### Shadow Vocabulary
- **`elevation-popover` (light):** `0 12px 28px -8px oklch(0.2 0.03 242 / 0.14), 0 2px 8px -2px oklch(0.2 0.03 242 / 0.06)` — Dropdowns, Select menus, Popovers, Toasts.
- **`elevation-overlay` (light):** `0 18px 44px -12px oklch(0.2 0.03 242 / 0.18), 0 4px 12px -4px oklch(0.2 0.03 242 / 0.08)` — Dialogs, AlertDialogs, Sheets.
- **`elevation-popover` (dark):** `0 12px 28px -8px oklch(0.05 0.02 244 / 0.55), 0 0 0 1px oklch(0.32 0.024 240 / 0.65)`.
- **`elevation-overlay` (dark):** `0 20px 48px -12px oklch(0.05 0.02 244 / 0.65), 0 0 0 1px oklch(0.32 0.024 240 / 0.7)`.

### Named Rules
**The Single-Declaration Elevation Rule.** Every surface declares elevation once: either a `1px` hairline border (stationary panes, cards, tables) or a soft offset shadow (transient overlays)—never both.

## Shapes

Controlled architectural radii separate structural containers from small interactive indicators.

- **Control & Input Radius (`8px` / `--radius-md`):** Buttons, Inputs, Select triggers, active rail links, and inline notice blocks. Compact `sm` buttons and icon controls tighten to `6px` (`--radius-sm`).
- **Card & Surface Radius (`12px` / `--radius-xl`):** Provider cards, KPI cards, chart panels, upload dropzone, and warning banners. Dialogs relax to `16px` (`--radius-2xl`).
- **Pill Radius (`9999px` / `--radius-pill`):** Status badges, verification chips, `Switch` tracks, inline citation pills, and scrollbar thumbs.
- **Border Rules:** Uniform `1px` solid hairlines on rounded boxes (`border-border`); structural pane seams use single-axis hairline dividers (`border-r` / `border-b`) between full-bleed layout columns.

## Components

Every primitive wraps Radix UI (`radix-ui`) or native HTML semantics with React 19 prop refs (zero `forwardRef`), explicit focus rings (`outline-none focus-visible:ring-3 focus-visible:ring-ring/35 focus-visible:border-ring`), and `prefers-reduced-motion` safety.

- **Buttons (`src/components/ui/button.tsx`):** Crisp, tactile action controls (`36px` default, `32px` `sm`, `40px` `lg`, `32–36px` square icon). Six variants: `default` (Deep Admiralty Blue fill, subtle `active:scale-[0.99]`), `secondary`, `outline` (Chart Paper Surface + Hairline Border), `ghost`, `destructive` (Contradiction Crimson), and `link`. Disabled drops to `opacity-50` with `pointer-events-none`.
- **Status Badges & Chips (`src/components/ui/badge.tsx`):** Pill indicators pairing a `1px` tinted border, low-chroma tinted background, high-contrast foreground text, and optional `12px` `lucide-react` icon across `high`, `medium`, `notFound`, `conflict`, `unresolved`, `crossChecked`, `default`, `secondary`, and `outline` variants.
- **Inline Citation Pills (`src/components/chat/markdown-with-citations.tsx`):** Compact clickable coordinate buttons (`[filename, p.X]` / `[filename, p.X–Y]`) with `translate="no"`, subtle Cross-Check Steel hover/rest, Caution Amber tint when `low_ocr_confidence` is true, and Deep Admiralty Blue active fill when inspected.
- **Cards (`src/components/ui/card.tsx`):** Flat `12px`-radius containers on Chart Paper Surface with `1px` Hairline Border, `20px` padding, and internal hairline dividers only—never nested inside another bordered `Card`.
- **Inputs, Selects & Switches (`src/components/ui/input.tsx`, `select.tsx`, `switch.tsx`):** `36px` controls (`32px` compact) with explicit `<label>` associations, `autoComplete="new-password"` + `spellCheck={false}` on write-only BYOK inputs, non-empty Radix `SelectItem` sentinels, `aria-invalid` crimson ring on validation errors, and accessible `Switch` toggles (`36px × 20px` track, `16px` thumb).
- **Hairline Tables (`src/components/ui/table.tsx`):** Dense `tabular-nums` data grids with Chart Paper Subtle header band (`36px` row height), single-axis horizontal row borders, hover tint, and right-aligned numeric columns.
- **Navigation Rail (`src/components/layout/sidebar-rail.tsx`, `primary-nav.tsx`, `workspace-switcher.tsx`):** Deep Maritime Slate surface carrying the Workspace Switcher popover (accessible name preserves visible workspace text verbatim for WCAG 2.5.3), 4 primary route links with `aria-current="page"`, inline-renameable Chat History list, and `Ctrl/Cmd + B` collapse toggle footer.
- **Decision Trace Timeline (`src/components/inspector/trace-timeline.tsx`):** Single-rail vertical registration timeline pairing step labels, referenced document chips, retrieved→kept counts, and duration-proportional horizontal bars in `JetBrains Mono` `tabular-nums`.
- **Overlays (`dialog.tsx`, `alert-dialog.tsx`, `sheet.tsx`, `popover.tsx`, `sonner.tsx`):** Focus-trapped modal dialogs (`Export Report`, `Import / Create Test Set`, `Version Conflict`, `Edit Metadata`, `Auth`), destructive confirmation AlertDialogs, responsive drawers (`MobileNav`, `RightInspectorPane`, `EvalCaseDrawer`), and themed `Sonner` toasts supporting `Escape` dismissal.

## Do's and Don'ts

### Do:
- **Do** use `oklch()` semantic CSS tokens from `globals.css` so light and dark polarities switch automatically with WCAG 2.1 AA contrast (`>= 4.5:1`).
- **Do** keep stationary surfaces flat with a single `1px` hairline border (`border-border`), reserving `--elevation-popover` and `--elevation-overlay` strictly for floating overlays.
- **Do** pair every icon-only button with an explicit `aria-label`, keep visible button text inside any custom `aria-label` (WCAG 2.5.3), and add `tabIndex={0}` + `role="region"` on scrollable preview canvases.
- **Do** apply `tabular-nums` and right-alignment to numeric table columns, latencies, token counts, costs, percentages, TPM caps, and cooldown timers.
- **Do** populate models, embedding profiles, document counts, and privacy notices strictly from live API responses/catalogs, and restrict browser `localStorage` production access exclusively to `src/lib/state/auth-store.ts` (plus `next-themes`'s `"theme"` key)—never storing BYOK keys.
- **Do** keep `zod` v4 in `jitless: true` mode (`src/lib/schemas/zod-config.ts`) so strict nonce-locked CSP emits zero `script-src: eval` violations.

### Don't:
- **Don't** place an eyebrow or kicker label above a heading.
- **Don't** add thick one-sided colored stripes (`border-l-2` through `border-l-8` or inset bars) onto rounded cards, banners, warnings, or callouts.
- **Don't** nest bordered `Card` containers inside another `Card`.
- **Don't** use `JetBrains Mono` as a decorative costume on prose headings or standard UI controls, and don't use emoji or raw Unicode glyphs in place of `lucide-react` icons.
- **Don't** combine a `1px` border with a wide soft shadow on the same element in light mode.
- **Don't** use `EventSource`, `forwardRef`, `as any`, `swr`, or hardcoded model IDs/doc counts anywhere in `frontend/src/`.
