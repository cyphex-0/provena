# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Already-scaffolded repository foundation (`frontend/`, managed exclusively with `npm` and committed `frontend/package-lock.json` — never `pnpm` or `yarn`):
- **Installed (`frontend/package.json`):** Next.js `16.5.3` App Router (`output: "standalone"`, top-level `turbopack.resolveAlias` stubbing `canvas`), React `19.3.1`, TypeScript `5.9.3` (`strict: true`), Tailwind CSS `4.3.3` (`@tailwindcss/turbopack`), ESLint `10` (`eslint-config-next`), Prettier `3.10.3`, Vitest `5.1.2` + `@testing-library/react` `16.3.3` + `jsdom`, and Playwright `1.66.1`.
- **Target Track 2 packages (planned per `implementation.md §2.2`, installed across `P20`–`P29`):** `shadcn/ui` (Radix primitives), `lucide-react`, `next-themes`, `sonner`, `@tanstack/react-query` v5, `zustand`, `zod`, `openapi-typescript`, `react-markdown`, `remark-gfm`, `rehype-sanitize`, `react-pdf` + version-locked `pdfjs-dist`, Recharts, `@dnd-kit/core` + `@dnd-kit/sortable`, `@marsidev/react-turnstile`, and `@axe-core/playwright`.
- **Backend boundary (complete, frozen for Track 2):** Decoupled Python `3.12` / FastAPI / SQLAlchemy `2.x` async / PostgreSQL `17` + `pgvector` (`halfvec`) + FTS + `pg_trgm` service in `backend/`. Zero shared runtime code; synchronized solely through `contracts/openapi.snapshot.json` and `contracts/sse-events.schema.json`.

## Users

- **Primary — Banking & FinTech Compliance Officers:** Cross-checking multi-decade SME/regulatory policies, scanned interest-rate annexures, and dated circulars (e.g., `BRPD-14`) where an outdated rule or misread table creates compliance risk.
- **Primary — Corporate Legal & Contract Auditors:** Decomposing questions across linked MSAs, SOWs, and NDAs to verify notice periods, IP ownership, and liability-cap overrides with clause- and page-level provenance.
- **Primary — Software Engineers & On-Call Incident Responders:** Tracing exact alphanumeric error codes (e.g., `ERR_409_IDEMPOTENCY`) across Markdown API docs, Architecture Decision Records (ADRs), and incident postmortems.
- **Primary — Financial & Research Analysts:** Reconciling quantitative figures extracted from annual-report charts and financial tables against management briefs.
- **Secondary — Technical Interviewers & Public Visitors:** Testing the pre-loaded read-only Demo Workspace with zero sign-up or API keys to evaluate Provena's ingestion, cross-checking, abstention, trace, and benchmark capabilities in under 60 seconds.

## Product Purpose

Provena is a production-grade, provider-agnostic document intelligence, multi-document cross-checking, and automated evaluation platform grounded strictly in user-uploaded documents. It exists for high-stakes domains where a single fabricated number, missed amendment, or unreadable scanned table causes financial, legal, or operational harm.

Success (PRD §10 Definition of Done) means a user or evaluator can:
1. Upload and process a 50+ page mixed document (digital text, scanned pages, and complex tables) with live progress and inspect clean per-page Markdown side-by-side against the original file.
2. Cross-check multiple linked documents (base policy, scanned annexure, newer amendment) with explicit update/conflict alerts and clickable page-level citations for every contributing file.
3. Retrieve exact alphanumeric identifiers and scanned table figures with verifiable source highlights.
4. Receive a 100% honest `"Not Found"` abstention on out-of-scope or unanswerable questions with zero hallucination.
5. Run and inspect an automated Evaluation Dashboard across 30+ categorized test cases proving measurable gains over a Basic Vector RAG baseline.
6. Operate at `$0` on free-tier provider pools with automatic rate-limit failover, while supporting Bring Your Own Key (BYOK) across major AI providers.

## Positioning

Unlike generic "Chat with PDF" wrappers that parse only clean digital text, miss exact codes, treat files in isolation, fabricate missing answers, and rely on manual spot-checking, Provena stands on **three non-negotiable pillars**:

1. **Reliability (Zero-Hallucination & Multi-Document Accuracy):** Page-by-page smart triage (fast digital extraction plus bilingual Vision structured parsing for scans, charts, dense tables, and legacy ANSI/Bijoy broken-CMap notices), hybrid exact-keyword + semantic search with multi-document diversity, multi-hop reference following across linked files, explicit conflict/amendment detection, self-grading with bounded query rewrite/retry, and a strict abstain policy.
2. **Transparency (Verifiable Provenance & Live Reasoning):** Clickable inline page-level citations mapped deterministically against the retrieved candidate pool, a dual-tab Inspector pairing highlighted source excerpts with a live millisecond Decision Trace, confidence levels (`High`, `Medium`, `Not Found`), low-OCR warnings, latency/token/cost metadata, and citation-backed Markdown/PDF exports.
3. **Measurability (Built-In Quality Benchmarks):** An integrated Evaluation Harness with categorized Golden Test Datasets (`single_doc`, `multi_doc_cross_check`, `scanned_table`, `unanswerable`), paced resumable execution, claim-level faithfulness and rubric correctness judging, separated inference vs. pacing vs. judge latency metrics, root-cause tagging, and A/B comparison against a Basic Vector RAG baseline on the exact same chunks and embeddings.

## Operating Context

- **Real-world document sets:** Mixed digital/scanned PDFs (including stamped notices, multi-page tables, charts, and diagrams), standalone images (`PNG`, `JPG`, `JPEG`, `WebP`), Markdown (`.md`), plain text (`.txt`), and CSV (`.csv`).
- **Bilingual EN/BN reality:** Pure English, pure Bengali, and mixed Bengali-English notices and circulars, including legacy ANSI/Bijoy (`SutonnyMJ`) fonts and broken `/ToUnicode` CMaps routed to Vision parsing and Bengali-capable PDF export.
- **Devices & environments:** Web application used on desktop, tablet, and mobile viewports (with desktop primary for three-pane analytical and side-by-side inspection workflows).
- **Dual-environment deployment topology:** Local Docker (`cookie` auth, `direct_backend` uploads, local object storage, Turnstile off) and cardless `$0` cloud primary (Vercel Hobby frontend, Render Free single-worker 512 MB RAM backend with ~60s cold starts, Neon Free Postgres + 5 GB S3 Object Storage, `bearer` auth, `presigned_s3` direct uploads, optional Cloudflare Turnstile on uncached custom Demo queries).
- **Free-tier operational constraints:** Upstream rate limits (RPM/RPD/TPM), daily quota exhaustion, temporary provider cooldowns, and potential free-tier prompt logging/retention require visible failover notices, pacing controls, and clear privacy disclosures on provider cards and Demo surfaces.

## Capabilities and Constraints

### In-Scope Screens (6 Total)
1. **Landing / Pre-Loaded Demo Workspace (`/`):** Zero-friction entry into a read-only canonical Demo Workspace with dynamic document count, 3 labeled one-click starter prompts (`Exact Lookup & Table`, `Multi-Doc Cross-Check & Conflict`, `Unanswerable Hallucination Trap`), and a prominent `"+ Create Your Own Workspace"` action.
2. **Three-Pane Analytical Chat Workbench (`/chat`):** Collapsible left sidebar (workspace switcher, primary navigation, saved per-visitor chat history), center stream (query scope selector, live status pills, confidence/cross-check/conflict badges, Markdown tables, clickable verified citation pills, latency/model/token/cost footer, copy/export/trace actions, EN/BN composer with Stop Generation), and collapsible right dual-tab Inspector (`Source Inspector` + live `Decision Trace`).
3. **Document Library & Upload Manager (`/documents`):** Multi-file drag-and-drop dropzone, preflight validation, duplicate skip and version-conflict choice (`Keep as Separate Version` / `Mark as Superseding Update`), live per-file and per-page ingestion queue (cancel, retry failed pages, continue Vision parsing), search/status/type/tag filters, bulk tag/delete, metadata/date/`Supersedes` editing, re-index, and empty-state sample loader.
4. **Side-by-Side Document Inspector (`/documents/[documentId]`):** Original PDF/image viewer with zoom, fit-width, and page navigation synced alongside un-stitched per-page extracted Markdown, tables, chart crops, extraction-mode metadata (`Digital` vs `Vision`), and low-OCR confidence warnings.
5. **Automated Evaluation Dashboard (`/evals`):** Dataset selector, create/import/export (`CSV`/`JSON`), paced resumable run launcher, 5-KPI Scorecard (Retrieval Recall, Faithfulness, Answer Correctness, Abstain Accuracy, Avg Latency / Total Cost), A/B comparison chart (`Basic Vector RAG` vs `Provena`), filterable test-results table, and detail drawer with Expected vs. Actual, trace snapshot, and root-cause tagging (`Ingestion`, `Retrieval`, `Reasoning`, `Hallucination`).
6. **AI Provider & BYOK Settings (`/settings`):** Masked credential cards (OpenRouter, Google Gemini, OpenAI, Anthropic Claude, Groq, Custom OpenAI-Compatible Endpoint) with `"Test Connection"` probe, task-based routing matrix (*Vision / Scanned Parser*, *Fast Agent Router & Grader*, *Final Answer Synthesizer*, plus optional embedding/reranker/eval judge overrides), re-index warning banner on embedding-space switch, drag-to-reorder fallback priority list, free-tier privacy notices, and usage/quota observability.

### Durable Functional, Security & Contract Constraints
- **Limits & recovery:** Dual upload limits (`50 MB` per file, `10` files per batch), env-configurable total page and per-job Vision caps (pausing cleanly at `pending_vision_limit` with a resume action), partial-page recovery without re-parsing ready pages, exact SHA-256 deduplication, and explicit `Keep Separate` vs `Supersede` handling.
- **Citation & verification contract:** Models emit `[[cN]]` markers validated deterministically against the retrieved candidate pool; verified markers render as clickable `[filename, p.X]` pills and unverified markers are stripped. Confidence levels are strictly `High`, `Medium` (capped when cited evidence carries low OCR confidence or partial support), and `Not Found` (strict abstain).
- **Conflict resolution matrix:** `supersedes` > `amends` > `dated_override` > `unresolved_conflict` (never silently guesses between undated contradictions).
- **Workspace & Demo isolation:** Strictly isolated workspaces with hard cascading deletes (storage objects + DB rows). Public Demo conversations/messages/traces are scoped per visitor even inside the shared read-only corpus.
- **7-layer Demo protection:** (1) read-only canonical corpus (`403 DEMO_READ_ONLY` on mutations and live Demo eval re-runs), (2) starter-prompt cache (`demo_response_cache`), (3) dual-bucket sliding-window session/IP rate limits, (4) global daily query/token circuit breaker (`429 DEMO_QUOTA_EXHAUSTED` with `Retry-After`), (5) concurrency cap + client-disconnect upstream cancellation, (6) tighter Demo execution ceilings, and (7) env-gated optional Cloudflare Turnstile strictly on uncached custom Demo queries.
- **Auth & BYOK secret boundary:** Instant anonymous session plus optional email/password account upgrade (`Argon2id`) that migrates workspaces and re-binds BYOK encryption AAD. In cross-origin `bearer` mode, `localStorage` holds **only** the opaque revocable session token (synced across tabs via `storage` events) — **zero BYOK API keys are ever stored in browser storage**. Keys are encrypted server-side (`AES-256-GCM` envelope crypto), unconditionally masked on read, and scrubbed from logs, traces, and exports. Custom endpoints enforce SSRF/DNS-rebinding guards.
- **Media & streaming boundary:** Zero `302` redirects for PDFs/assets — endpoints mint JSON `{ url, expires_in, content_type }` (presigned S3 GET or absolute HMAC-signed local Range URLs), and page Markdown embeds assets strictly via sanitized `provena-asset:<asset_id>` refs. SSE uses `fetch` + `ReadableStream` + `AbortController` (never browser `EventSource`).
- **Frozen contract & zero hardcoding:** Synchronized strictly to `contracts/openapi.snapshot.json` (`OpenAPI 3.1.0`, `57` paths, `66` operations, `111` schemas) and `contracts/sse-events.schema.json` (Draft 2020-12: `8` chat + `3` ingestion SSE events). Never hardcode document counts, model IDs, pricing rates, provider URLs, or quota constants in application source.
- **Export:** Single-answer and full-conversation export to Markdown or Bengali-capable PDF (with graceful Markdown fallback when PDF rendering times out or is unavailable).

### Explicit v1 Non-Goals (PRD §8)
- Real-time collaborative document editing (Google Docs-style editing).
- Audio/video file transcription (`MP3`/`MP4`).
- Enterprise SSO / multi-tenant organization billing.
- Live web browsing / general internet search (strictly grounded in uploaded documents).
- Fine-tuning custom LLMs from scratch.

## Brand Commitments

- **Name:** `Provena` (derived from *Provenance* — the documented, verifiable origin of every fact).
- **Positioning stance:** Direct, evidence-first product aimed at high-stakes professional users (compliance, legal, engineering, finance) and technical evaluators.
- **UI voice rule (binding, non-visual):** Neutral, analytical, evidence-first copy. Avoid marketing hype, filler superlatives, and AI buzzwords. State uncertainty plainly whenever OCR confidence is low, sources conflict or supersede one another, results rely on cached fixtures, or evidence is absent.
- **Open / undecided assets:** No finalized logo SVG, standalone tagline, or custom production domain exists yet; do not invent or claim finalized brand marks, customer logos, or domain URLs.

## Evidence on Hand

- **Canonical Demo Corpus (`backend/seed/demo_corpus/`):**
  - `SME_Loan_Policy_2023.pdf` (2 pages, `digital`, `2023-03-15`)
  - `Annexure_B_Interest_Rates_2024.pdf` (2 pages, `scanned`, `2024-01-10`; multi-page stitched table p.1–2; `low_ocr_confidence: true` on p.2)
  - `BRPD_Circular_14_2025.pdf` (2 pages, `digital`, `2025-02-01`; `BRPD-14`, `supersedes` 2023 policy, `amends` Annexure-B)
  - `BRPD_Notice_Bangla_2025.pdf` (1 page, `mixed`, `2025-02-05`; bilingual EN/BN notice flagged `bijoy_broken_cmap`)
  - Static PNG assets: `backend/seed/demo_corpus/assets/annexure_b_p1_render.png`, `backend/seed/demo_corpus/assets/annexure_b_chart_p1.png`
  - Manifest & starter cache: `backend/seed/demo_corpus/corpus_manifest.json`, `backend/seed/demo_corpus/starter_prompts_cache.json` (`exact_lookup_table`, `multi_doc_conflict`, `unanswerable_trap`)
- **Golden Eval Dataset (`backend/seed/demo_golden_dataset.json`):** 36 categorized cases (`10` `single_doc`, `10` `multi_doc_cross_check`, `8` `scanned_table`, `8` `unanswerable` with `should_abstain: true`).
- **Explicit absences (do NOT fabricate):** All seeded chunks, embeddings, starter prompt caches, and pre-seeded Baseline vs. Provena eval runs are **static pre-`P18` dev/CI fixtures (`0` live AI calls)** pending live provider API keys and the post-`P18` live re-seed gate. No live benchmark percentages, customer testimonials, third-party reviews, or production uptime metrics exist yet; future UI copy must never fabricate or present static fixture numbers as live production results.

## Product Principles

1. **Grounded provenance over fluency:** Never fill evidence gaps with outside knowledge. Every factual claim must map to a verified source passage or trigger an honest abstention.
2. **Inspectable reasoning over black boxes:** Surface how each answer was produced — query steps, referenced documents, conflict or supersede triggers, low-OCR warnings, latency, and cost — alongside the answer itself.
3. **Measured quality over anecdotal demos:** Validate retrieval and generation changes with standardized, resumable A/B benchmarks separating inference latency from pacing and judging overhead.
4. **Zero-cost resilience without vendor lock-in:** Keep models, dimensions, limits, and pricing strictly externalized in config catalogs with automatic rate-limit failover and first-class encrypted BYOK support.
5. **Safe-by-default public experimentation:** Make the Demo Workspace instant to try while strictly isolating visitor chats, defending free-tier quotas across 7 layers, and disclosing free-tier privacy caveats honestly.

## Accessibility & Inclusion

- **Standard:** Target **WCAG 2.1 AA** conformance, with automated `@axe-core/playwright` audits planned in Track 2/3 alongside semantic markup and clear focus management.
- **Keyboard operation:** Full keyboard navigation across dialogs, drawers, tables, tabs, and workbench workflows, including documented shortcuts (`Cmd/Ctrl + B` collapsible sidebar, `Enter` to send / `Shift + Enter` for newline in composer) and keyboard-accessible fallback priority reordering (`@dnd-kit`).
- **Bilingual EN/BN inclusion:** First-class input, display, citation, search, and export handling for English, Bengali, and mixed Bengali-English text (including Bengali numerals and legacy Bijoy scanned-notice routing).
- **Responsive access:** Usable across desktop, tablet, and mobile viewports without trapping critical verification actions behind hover-only interactions.
