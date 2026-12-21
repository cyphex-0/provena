# Product Requirements & Functional Specification: Provena

### (Agentic Hybrid RAG, Multi-Document Cross-Checking & Automated Evaluation Platform)

> **Document Type:** Exhaustive Product Requirements Document (Non-Technical PRD)  
> **Product Name:** **Provena** *(derived from "Provenance" — the documented, verifiable origin of every fact)*  
> **Purpose:** Serve as the single, unambiguous source of truth for what **Provena** does, who uses it, how every screen, button, and edge case behaves, what is explicitly out of scope, and what "Done" looks like before technical architecture begins.

---

## 1. Executive Summary & Core Vision

### What Is Provena?
**Provena** is a **production-grade intelligent document analysis, multi-document cross-checking, and knowledge verification platform**. It is engineered for high-stakes domains—banking, finance, legal, compliance, and software engineering—where a single fabricated number, a missed policy amendment, or an unread scanned table can cause severe financial, legal, or operational damage.

Unlike basic AI document chatbots that simply upload a file and guess answers, Provena is built on **three non-negotiable product pillars**:

1. **Reliability (Zero-Hallucination & Multi-Document Accuracy):** Provena ingests messy real-world files (scanned PDFs, tables, charts, bilingual Bengali-English notices, Markdown, CSV), combines exact keyword lookup with semantic understanding, actively cross-checks multiple linked documents, flags contradictions or newer amendments, and strictly refuses to guess when evidence is missing.
2. **Transparency (Verifiable Provenance & Live Reasoning):** Every factual claim is backed by clickable, page-level citations from each contributing file. Users can inspect the original source side-by-side and watch a live **Decision Trace** showing how Provena decomposed the question, which files it checked, and why it reached its conclusion.
3. **Measurability (Built-In Quality Benchmarks):** Instead of relying on subjective "it looks good" testing, Provena ships with an **Automated Evaluation Harness** that runs standardized test suites and proves system quality with hard numbers—Retrieval Recall, Faithfulness, Answer Correctness, Abstain Accuracy, Latency, and Cost.

### Generic "Chat with PDF" vs. Provena

| Dimension | Generic "Chat with PDF" Wrapper | Provena (Production-Grade Product) |
| :--- | :--- | :--- |
| **Input Files** | Clean digital text PDFs only; fails on scans and breaks tables | Digital PDFs, scanned image-only PDFs, photos, multi-page tables, charts, Markdown, CSV |
| **Multi-Document Logic** | Treats files as isolated text chunks; misses cross-references | Actively follows links across files, synthesizes scattered facts, and detects conflicts/updates |
| **Exact Code Lookup** | Frequently misses exact IDs (`BRPD-14`, `ERR_409`, `Section 12B`) | Hybrid Search combines exact keyword matching with semantic intent |
| **Missing Information** | Confidently fabricates a plausible-sounding wrong answer | Strict Abstain Policy: clearly states the information is not in the documents |
| **Verification UX** | Black-box text reply with vague or unclickable references | Clickable inline citations per file + highlighted Source Inspector + live Decision Trace |
| **Quality Assurance** | Manual spot-checking ("I tested 2 questions") | Automated Evaluation Dashboard with 30–50+ categorized test cases and A/B benchmarks |
| **Cost & Uptime** | Breaks when one paid API key runs out or hits rate limits | Runs at \$0 on free-tier pool + Bring Your Own Key (BYOK) + automatic rate-limit fallback |

### The End Goal
To ship a complete, live, portfolio-ready AI product where any user or technical interviewer can open **Provena**, test pre-loaded or newly uploaded real-world documents, and immediately observe:
* Clean ingestion of messy, scanned, bilingual, and table-heavy documents with side-by-side verification.
* Accurate multi-document cross-checking with automatic conflict/amendment alerts and clickable page-level citations.
* 100% honest *"Not Found"* responses on unanswerable questions.
* Full observability via live Decision Trace, confidence badges, latency, and cost tracking.
* An interactive Evaluation Dashboard proving measurable improvement over a basic RAG baseline.
* Smooth operation at \$0 cost with automatic provider fallback and full BYOK flexibility.

---

## 2. Deep Problem Analysis (Why Real Teams Need Provena)

1. **The Scanned & Messy Document Reality:** In banks, law firms, and government offices, 60–70% of critical documents are scanned PDFs, stamped letters, multi-column circulars, or mixed Bengali-English notices. Standard tools extract blank text or destroy table rows, rendering the AI blind to the most important numbers.
2. **Fragmented Knowledge Across Linked Files:** Real-world answers rarely live in one file. A base rule sits in `Policy_2022.pdf`, a fee table sits in `Annexure_B.pdf`, and an interest rate revision sits in `Circular_2025.pdf`. Single-pass search grabs one file and delivers an outdated or half-true answer.
3. **Exact Identifier Blindness:** Professionals search by exact codes—circular numbers (`BRPD-14`), error codes (`PAY_409`), SKU numbers, or legal clauses (`Section 12B`). Pure semantic search treats these as fuzzy concepts and retrieves irrelevant paragraphs.
4. **Silent Hallucinations:** When information is missing, standard AI fills the gap using general world knowledge or fabrication—without warning the user. One fabricated rate or clause destroys user trust permanently.
5. **The Black-Box Trust Barrier:** Compliance officers, lawyers, and senior engineers will not act on an AI answer unless they can click a citation, see the exact highlighted passage in the original document, and verify how the AI connected the dots.
6. **Invisible Quality Regressions:** Without an automated evaluation suite, tweaking one part of an AI pipeline often silently degrades another, with no objective way to measure progress.
7. **Vendor Lock-In & Quota Crashes:** Relying on a single AI provider means the product stops working the moment a rate limit is hit, a free quota expires, or an upstream service goes down.

---

## 3. Target Users, Personas & Concrete Multi-Document Scenarios

### Persona 1: Banking & FinTech Compliance Officer
* **Document Set:** `SME_Loan_Policy_2023.pdf` (45-page mixed digital/scanned PDF), `Annexure_B_Interest_Rates.pdf` (scanned table), and `BRPD_Circular_14_2025.pdf` (2-page amendment).
* **Query:** *"For a women-owned SME manufacturing loan of 40 lakh BDT, what is the maximum interest rate, what collateral is required, and did BRPD-14 (2025) change any rule from 2023?"*
* **Expected Provena Behavior:**
  * Locates `BRPD-14` via exact keyword search and SME manufacturing rules via semantic search.
  * Extracts the exact rate from the scanned table in `Annexure_B`.
  * Cross-checks the 2023 policy against the 2025 circular, triggers a **"Conflict / Update Detected"** callout showing the old vs. new rule, and cites exact page numbers from all three files.

### Persona 2: Corporate Legal & Contract Auditor
* **Document Set:** `Master_Services_Agreement.pdf` (MSA), `Statement_of_Work_Q3.pdf` (SOW), and `Mutual_NDA.pdf`.
* **Query:** *"What is the termination notice period, who owns IP created during Q3, and does the SOW override the MSA's liability cap?"*
* **Expected Provena Behavior:**
  * Decomposes the query into three sub-questions.
  * Pulls notice period from MSA, IP ownership from SOW + NDA, and compares liability clauses across MSA and SOW.
  * Explicitly flags whether the SOW overrides the MSA cap, with clickable citations to each contract's exact section and page.

### Persona 3: Software Engineer / On-Call Incident Responder
* **Document Set:** `Payment_API_Docs.md`, `Checkout_Architecture_ADR.pdf`, and `Postmortem_Nov_2025.pdf`.
* **Query:** *"We are seeing `ERR_409_IDEMPOTENCY` in production. Which service throws it, what triggers it, and what exact rollback or fix worked during the November incident?"*
* **Expected Provena Behavior:**
  * Pinpoints `ERR_409_IDEMPOTENCY` in the Markdown API docs, links the owning microservice from the ADR, and pulls the exact mitigation steps from the November postmortem.

### Persona 4: Financial & Research Analyst
* **Document Set:** `Annual_Report_2025.pdf` (contains bar/line charts and financial tables) and `Q4_Management_Brief.pdf`.
* **Query:** *"Compare the Q3 revenue growth shown in the Annual Report chart against management's explanation in the Q4 Brief."*
* **Expected Provena Behavior:**
  * Reads the chart data extracted during ingestion, cross-references it with the Q4 text brief, and renders a structured comparison table with clickable citations to both files.

---

## 4. Information Architecture & Screen-by-Screen UI/UX Blueprint

Provena is designed as a **clean, analytical workbench**—not a bare chatbox. Every screen defines explicit **Empty, Loading, Active, and Error states**, plus keyboard shortcuts and micro-interactions.

### Screen 1: Landing / Pre-Loaded Demo Workspace
* **Purpose:** Zero-friction onboarding so any user or interviewer can test the full system in 30 seconds without uploading files or entering API keys.
* **Elements:**
  * A ready-to-use **Demo Workspace** pre-loaded with 3–4 realistic linked documents (including a scanned table and an amendment file).
  * **3 One-Click Starter Prompts** clearly labeled by test type:
    1. *Exact Lookup & Table Query*
    2. *Multi-Document Cross-Check & Conflict Query*
    3. *Unanswerable Hallucination Trap Query*
  * Prominent **"+ Create Your Own Workspace"** button.

### Screen 2: Three-Pane Analytical Chat Workbench (Primary Screen)
* **Left Navigation Sidebar (Collapsible, shortcut `Cmd/Ctrl + B`):**
  * Workspace Switcher dropdown (`+ New Workspace`, rename, delete with confirmation modal).
  * Main Navigation tabs: **Chat Workbench**, **Document Library**, **Eval Dashboard**, **Provider Settings**.
  * Saved **Chat History** list for the active workspace (auto-titled from the first prompt, inline renameable, deletable).
* **Center Pane (Conversation & Query Area):**
  * **Top Bar:** Active Workspace name + **Query Scope Selector** (`All Documents (5)` or click to filter by specific files or tags).
  * **Message Stream:** Clean user prompts and structured streaming AI responses containing:
    * *Top Badge Strip:* **Confidence Badge** (`High` / `Medium` / `Not Found`), **Cross-Check Badge** (`Cross-Checked across 3 Docs`), and optional **Conflict / Update Detected** banner.
    * *Rich Markdown Body:* Headings, bullet points, comparison tables, and clickable inline citation pills (`[Policy_2023.pdf, p.4]`).
    * *Bottom Transparency Footer:* Latency (`2.1s`), Model Used, Token Count, Estimated Cost (`$0.000`), and action buttons (`Copy Markdown`, `Export Report`, `View Trace`).
  * **Bottom Input Bar:** Multi-line text input (supports English & Bengali), `Enter` to send, `Shift + Enter` for newline, character counter for very long prompts, and a **Stop Generation** button while streaming.
* **Right Inspector Pane (Collapsible, Dual-Tab):**
  * **Tab 1 — Source Inspector:** Opens automatically when a user clicks any inline citation. Displays the exact source file, page number, section heading, and the highlighted supporting passage—plus a button to open the full Side-by-Side Document Inspector.
  * **Tab 2 — Decision Trace:** Shows the live, step-by-step execution timeline of the agent for the selected answer (Decomposition → Search Hops → Reranking → Self-Grading → Final Synthesis) with millisecond timing per step.
* **Loading & Streaming State:** While the agent is working, the center pane shows live status pills (*"Decomposing query..."* → *"Searching 3 documents..."* → *"Cross-checking Amendment_2025.pdf..."* → *"Verifying evidence..."*) before tokens begin streaming.

### Screen 3: Document Library & Upload Manager
* **Top Upload Dropzone:** Drag-and-drop or browse for multiple files simultaneously (`PDF`, `PNG`, `JPG`, `WebP`, `MD`, `TXT`, `CSV`).
* **Live Processing Queue:** Shows real-time per-file and per-page progress (`Queued → Triage → Fast-Parsing p.1-3 → Vision-Parsing p.4 → Indexing → Ready`) with a **Cancel** button for active jobs and a **Retry Failed Pages** button for partial failures.
* **Toolbar:** Search by filename, filter by Status (`Ready`, `Processing`, `Partial`, `Failed`), filter by Type (`Digital`, `Scanned`, `Mixed`, `Image`, `CSV`), and bulk-select actions (`Add Tag`, `Delete Selected`).
* **Document Table:** Displays File Name, Type Badge, Page Count, Size, Upload Date, Custom Tags, Status Badge, and Quick Actions (`Inspect`, `Edit Tags / Supersedes`, `Re-Index`, `Delete`).
* **Empty State:** Friendly illustration + drag-and-drop prompt + **"Load Sample Documents"** button.

### Screen 4: Side-by-Side Document Inspector (Modal / Full View)
* **Left Panel:** Original uploaded PDF page or image viewer with zoom (`+` / `-` / Fit Width) and page navigation (`Prev` / `Next` / Jump to Page).
* **Right Panel:** Clean extracted Markdown representation (with rendered tables and chart descriptions) synchronized to the same page number.
* **Page Metadata Bar:** Shows whether the current page used **Fast Digital Extraction** or **Vision Parsing**, plus a **Low OCR Confidence** warning badge if the scan was blurry.

### Screen 5: Automated Evaluation Dashboard
* **Top Control Bar:** Dataset selector dropdown, **"+ Import / Create Test Set"** button, **"Run Evaluation"** primary button, and **"Compare Runs (A/B)"** toggle.
* **Scorecard Row (5 KPI Cards):** Retrieval Recall (%), Faithfulness (%), Answer Correctness (%), Abstain Accuracy (%), and Avg Latency / Total Cost.
* **A/B Comparison Panel:** Side-by-side visual bar chart comparing **Basic RAG (Baseline)** vs. **Provena (Hybrid + Agentic Multi-Doc)** across all metrics.
* **Test Results Table:** Filterable by Category (`Single-Doc`, `Multi-Doc Cross-Check`, `Scanned/Table`, `Unanswerable`) and Status (`Passed`, `Needs Review`, `Failed`). Clicking any row opens a detail drawer showing Expected Answer, Actual Answer, Retrieved Sources, Decision Trace, and Root-Cause Tagging.

### Screen 6: AI Provider & BYOK Settings
* **Provider Cards:** Clean configuration cards for OpenRouter, Google Gemini, OpenAI, Anthropic Claude, Groq, and Custom OpenAI-Compatible Endpoint—each with a masked API Key field, active toggle, and **"Test Connection"** button (returns green `Connected (320ms)` or exact error reason).
* **Task-Based Routing Matrix:** Dropdowns to assign models to three roles: *Vision / Scanned Parser*, *Fast Agent Router & Grader*, and *Final Answer Synthesizer*.
* **Fallback Priority List:** Drag-to-reorder list of backup providers with toggle switches for automatic rate-limit failover.
* **Usage & Quota Panel:** Request counts, token usage, fallback events triggered, and estimated cost per provider.

---

## 5. Complete End-to-End User Journeys (8 Flows)

1. **Flow 1 — Instant Demo Onboarding:** User lands on the pre-loaded Demo Workspace → clicks the Multi-Document Cross-Check starter prompt → watches live Decision Trace → clicks a citation to verify the highlighted source → understands Provena's full value in under 60 seconds.
2. **Flow 2 — Mixed Document Upload & Partial Recovery:** User uploads 4 files (including a 30-page scanned PDF) → Page Triage routes digital pages to fast-path and scanned pages to vision-path → Page 18 hits a temporary network hiccup → other 29 pages finish cleanly → user clicks **"Retry Failed Page (1)"** → all 30 pages become Ready → user verifies tables in the Side-by-Side Inspector.
3. **Flow 3 — Exact Code & Table Lookup:** User asks for `BRPD-14` fee limits → Hybrid Search matches the exact code + table headers → returns exact figures with clickable page citation.
4. **Flow 4 — Multi-Document Cross-Check & Conflict Resolution:** User asks a policy question spanning 3 linked files → Agent decomposes query → Hop 1 finds a reference to `Annexure-B` → Hop 2 fetches `Annexure-B` and `Amendment_2025.pdf` → Agent detects that 2025 overrides 2023 → displays **"Cross-Checked across 3 Docs"** + **"Conflict / Update Detected"** banner + structured timeline answer with citations from all 3 files.
5. **Flow 5 — Unanswerable Hallucination Trap:** User asks something completely outside the uploaded files → Agent searches → Self-Grading fails → Agent rewrites query once and searches again → still no evidence → returns gray **"Not Found"** badge and honest refusal with zero fabrication.
6. **Flow 6 — Multi-Turn Follow-Up:** User asks *"What is the collateral requirement for Standard SME loans?"* → gets answer → follows up with *"What about Women-Owned loans?"* → Provena resolves conversational context automatically and retrieves the exact comparative rules.
7. **Flow 7 — Automated Eval Run & Root-Cause Debugging:** User opens Eval Dashboard → runs 35-question Golden Dataset with rate-limit-safe pacing → reviews 5-metric Scorecard and A/B chart → filters to **"Failed (2)"** → inspects trace → identifies a blurry scan issue and tags root cause.
8. **Flow 8 — Zero-Cost Rate-Limit Failover:** User runs heavy queries on the free-tier pool → Primary free provider returns rate-limit → Provena automatically switches to Backup Provider #1, completes the answer without crashing, logs the failover event, and shows a subtle toast notification.

---

## 6. Exhaustive Feature & Business-Rule Specifications (Modules 1–7)

### Module 1: Smart & Multi-Format Document Ingestion Engine
* **Supported Formats:** Digital PDF, Scanned/Image PDF, `PNG`, `JPG`, `JPEG`, `WebP`, `Markdown (.md)`, `Plain Text (.txt)`, `CSV (.csv)`.
* **File Limits & Validation:** Clear user-facing limits (e.g., max 50MB per file, max 10 files per batch) validated immediately before upload begins.
* **Page-by-Page Smart Triage:**
  * *Digital Page Rule:* If a page has sufficient clean selectable text and no complex multi-column tables/charts → Fast Digital Path (instant, \$0 cost).
  * *Visual Page Rule:* If a page has minimal/no selectable text (scanned), dense tables, multi-column layouts, or charts → Vision Structured Parsing Path.
* **Layout, Table & Bilingual Preservation:**
  * Converts visual tables into clean Markdown tables while preserving headers, rows, columns, and numeric accuracy.
  * Detects and stitches tables that continue across consecutive pages without losing column headers.
  * Strips repetitive page headers, footers, page numbers, and diagonal watermarks.
  * Handles pure English, pure Bengali, and mixed Bengali-English documents accurately.
* **Chart, Graph & Diagram Handling:**
  * Extracts structured textual descriptions of labels, axes, trends, and key data points for searchability, while retaining a link to the original cropped visual for verification.
* **Metadata & Provenance:** Every extracted unit permanently carries `File Name`, `Page Number`, `Section Heading`, `Document Date/Year` (auto-detected or user-tagged), and `Extraction Mode` (`Digital` vs. `Vision`).
* **Duplicate & Version Rules:**
  * Exact duplicate upload → detected immediately, skipped to save time/quota, user notified via toast.
  * Same filename / updated content → prompts user: *"Keep as Separate Version"* or *"Mark as Superseding Update"*.

### Module 2: Knowledge Base & Workspace Management
* **Workspace Isolation:** Unlimited isolated workspaces; zero cross-contamination of search results or chat history between workspaces.
* **Library Controls:** Search files by name, filter by status/type/tag, bulk delete, re-index individual files, and edit metadata tags (`Year`, `Category`, `Document Type: Policy / Amendment / Annexure`).
* **Explicit Document Relationships:** Users can optionally tag a file as *"Supersedes [Older File]"* to give the conflict-resolution engine explicit authority.
* **Query Scope Filtering:** Users can restrict any chat query to **"All Workspace Files"**, specific checked files, or specific tags (e.g., *"Only 2025 Documents"*).
* **Clean Deletion Policy:** Deleting a file or workspace permanently removes all associated extracted text, search indexes, and cached pages so deleted content can never leak into future answers.

### Module 3: Hybrid Search & Precision Retrieval
* **Dual Search Engine:**
  * *Semantic Search:* Captures meaning, synonyms, and cross-lingual intent (e.g., Bengali query matching English document text).
  * *Exact Keyword Search:* Pinpoints exact alphanumeric IDs (`BRPD-14`, `ERR_409`), legal sections, dates, and quoted phrases.
* **Metadata Pre-Filtering:** Applies workspace, file-scope, and tag filters before ranking.
* **Fusion & Reranking:** Combines results from both search methods and applies a second-stage relevance filter to keep only the highest-signal passages.
* **Multi-Document Diversity Rule:** Prevents a single large document (e.g., a 200-page manual) from taking up all retrieved slots—guaranteeing that relevant passages from smaller linked files (e.g., a 2-page amendment) are also included.

### Module 4: Agentic Brain, Multi-Document Cross-Checking & Self-Correction
* **Query Classification:** Automatically classifies incoming prompts as: (1) Single-Fact Lookup, (2) Multi-Part Comparison, (3) Multi-Document Cross-Check, or (4) Conversational Follow-Up.
* **Query Decomposition:** Breaks compound questions into focused sub-queries so every part of the user's question is addressed.
* **Multi-Document Cross-Checking & Multi-Hop Reasoning:**
  * *Reference Trail Following (Multi-Hop):* If Document A states *"See Annexure-B"* or *"Refer to Circular 2025-04"*, the agent recognizes the incomplete chain and automatically executes Hop 2 to retrieve the referenced file.
  * *Cross-Document Synthesis:* Combines scattered facts from 2, 3, or more files into one coherent, structured answer with per-fact file attribution.
  * *Conflict & Amendment Resolution Matrix:*
    * **Dated Override (2023 vs. 2025):** Presents the timeline clearly (*"2023 Policy stated X; 2025 Amendment updated this to Y"*) and triggers the **Update Detected** callout.
    * **Explicit Supersede Tag:** Prioritizes the superseding file while still referencing the superseded rule for transparency.
    * **Undated Contradiction:** Never guesses which is right—flags an **"Unresolved Conflict"** callout and presents both sources side by side for human judgment.
* **Self-Grading (Evidence Verification):** Evaluates whether retrieved passages actually answer every part of the question before generating the final response.
* **Automatic Query Rewrite & Retry:** If self-grading deems evidence weak or incomplete, rewrites the query with alternative terms and retries search.
* **Guardrails:** Hard cap on maximum hops/retries (e.g., max 2–3 cycles) to guarantee bounded latency and prevent infinite loops.
* **Strict Abstain & Partial-Answer Rules:**
  * *Nothing Found:* Strictly refuses to use outside knowledge; returns gray **"Not Found"** badge and honest refusal.
  * *Partially Found:* Answers the supported sub-question(s) with full citations and explicitly states which sub-question(s) had no supporting evidence in the documents.
* **Conversational Follow-Up Memory:** Resolves pronouns and references from previous turns in the same chat session before running retrieval.

### Module 5: Analytical Workbench, Citations & Decision Trace
* **Inline Citation Format:** Every factual claim includes compact, clickable pills (e.g., `[Policy_2023.pdf, p.4]`, `[Amendment_2025.pdf, p.2]`). Clicking highlights the exact passage in the Source Inspector.
* **Confidence Scoring Rubric:**
  * **High Confidence (Green):** Direct, explicit evidence found in documents with strong self-grading score and zero unresolved conflicts.
  * **Medium Confidence (Yellow):** Partial evidence found, requires inference across sections, or relies on a page flagged with *Low OCR Confidence*.
  * **Not Found (Gray):** Insufficient or zero supporting evidence in the uploaded documents.
* **Cross-Check & Conflict Badges:** Visually highlights multi-file synthesis (`Cross-Checked across N Docs`) and any detected contradiction or amendment update.
* **Live Decision Trace:** Expandable timeline showing sub-queries, hops executed, files inspected, passages retrieved vs. kept after reranking, self-grading outcome, and millisecond latency per step.
* **Export:** One-click export of a single verified answer or full conversation—with inline citations and a bibliography of source files—as **Markdown** or **PDF**.

### Module 6: Automated Evaluation & Quality Benchmark (Evaluation Harness)
* **Golden Test Dataset Schema:** Each test case stores `ID`, `Question`, `Category`, `Expected Ground-Truth Answer`, `Expected Source File(s) & Page(s)`, and `Should Abstain (Yes/No)`. Supports UI editing and `CSV`/`JSON` import-export.
* **Sample Golden Test Dataset (Illustrative Rows):**

| ID | Category | Question | Expected Source(s) | Should Abstain? |
| :--- | :--- | :--- | :--- | :--- |
| `T-01` | Single-Doc Fact | What is the standard processing fee for SME loans? | `SME_Policy_2023.pdf (p.8)` | No |
| `T-02` | Multi-Doc Cross-Check | What is the updated max interest rate for women-owned SME loans after BRPD-14? | `SME_Policy_2023.pdf (p.12)`, `BRPD_14_2025.pdf (p.1)` | No |
| `T-03` | Scanned Table / Code | According to Annexure-B Row 4, what is the collateral threshold for 40 lakh BDT? | `Annexure_B_Rates.pdf (p.2)` | No |
| `T-04` | Unanswerable Trap | What is the cryptocurrency lending interest rate for 2027? | *None* | **Yes** |

* **Rate-Limit-Safe Runner:** Executes test suites sequentially with configurable pacing so free-tier API quotas are never exhausted mid-run.
* **5-Metric Quality Scorecard & Target KPIs:**
  1. **Retrieval Recall (%):** Target `≥ 85%` (vs. Basic RAG baseline ~65%).
  2. **Faithfulness / Groundedness (%):** Target `≥ 95%` (near-zero hallucination).
  3. **Answer Correctness (%):** Target `≥ 85%`.
  4. **Abstain Accuracy (%):** Target `100%` on unanswerable trap questions.
  5. **Latency & Cost Profile:** Average latency `< 3.0s` (single-hop) / `< 6.0s` (multi-hop); \$0 on free-tier pool.
* **A/B Baseline Comparison:** Compares **Basic Vector RAG (Baseline)** against **Provena (Hybrid + Agentic Multi-Doc)** on the exact same dataset.
* **Failed Case Inspector:** Filter to failed/low-scoring tests, inspect Expected vs. Actual output + Decision Trace, and tag root cause (`Ingestion`, `Retrieval`, `Reasoning`, or `Hallucination`).

### Module 7: Flexible AI Provider, Zero-Cost & BYOK Management
* **BYOK Support:** Plug in keys for OpenRouter, Google Gemini, OpenAI, Anthropic Claude, Groq, or any OpenAI-compatible endpoint, with a **"Test Connection"** verifier.
* **Task-Based Routing:** Assign separate models for *Vision/Scanned Parsing*, *Fast Agent Routing/Grading*, and *Final Answer Synthesis*.
* **Automatic Rate-Limit Fallback:** Configurable priority list; if a provider hits a rate limit or errors out repeatedly, it enters a temporary cooldown and traffic routes seamlessly to the next healthy backup provider.
* **Usage & Quota Observability:** Tracks requests, tokens, failover events, and estimated spend per provider.
* **Key Privacy:** API keys are masked after entry and never leaked in UI logs, traces, or exported reports.

---

## 7. Complete Error & Edge-Case Matrix

| Scenario | System Behavior | User-Facing Feedback & Recovery Action |
| :--- | :--- | :--- |
| **Password-protected or corrupted PDF** | Rejects cleanly before indexing; never crashes queue | Error badge: *"Cannot read encrypted/corrupted file."* Action: *Remove* |
| **Blank page inside PDF** | Skipped automatically during triage | Logged in page metadata as `Skipped (Blank)` |
| **Blurry / low-res scanned page** | Parsed via Vision Path; flagged with low confidence | Yellow badge: *"Low OCR Confidence on p.14"* in Inspector |
| **Partial page failure (network hiccup)** | Other pages finish and become searchable | Status: `Partial (29/30)`. Action: **"Retry Failed Pages (1)"** |
| **Duplicate file uploaded** | Content hash matches existing file; skips re-parsing | Toast: *"Already indexed — skipped to save quota."* |
| **All free providers rate-limited** | Exhausts fallback list gracefully | Clear banner: *"All active providers are rate-limited. Retry in 60s or add a BYOK key."* |
| **User asks empty / gibberish query** | Blocks submission client-side | Subtle hint: *"Please enter a clear question about your documents."* |
| **User queries an empty workspace** | Does not invoke AI models | Prompt card: *"Upload at least one document to start querying."* |

---

## 8. Explicit Out-of-Scope / Non-Goals (Scope Protection)

To ensure Provena ships on time with high polish, the following are **explicitly out of scope** for v1:
* Real-time collaborative document editing (Google Docs-style editing).
* Audio/video file transcription (MP3/MP4).
* Enterprise SSO / multi-tenant organization billing.
* Live web browsing / general internet search (Provena is strictly grounded in uploaded documents to guarantee zero-hallucination provenance).
* Fine-tuning custom LLMs from scratch.

---

## 9. Detailed 4-Phase Roadmap (Starting Point → End Goal)

| Phase | Core Focus | Key Deliverables | Phase Acceptance Criteria |
| :--- | :--- | :--- | :--- |
| **Phase 1: Core Foundation (Starting Point)** | Smart Ingestion + Hybrid Search + Basic Citations | Workspaces, digital + scanned PDF/image/CSV upload, Page Triage, Side-by-Side Markdown Inspector, Hybrid Search, streaming answers with page citations. | Upload a mixed digital + scanned PDF with a table; verify clean Markdown preview and accurate cited answers to both semantic and exact-code queries. |
| **Phase 2: Agentic Brain & Cross-Check** | Multi-Doc Cross-Check + Self-Correction + Trace UI | Query decomposition, Multi-Hop reference following, Cross-Document synthesis, Conflict/Update detection, Self-Grading, Auto Rewrite, Strict Abstain, clickable Source Inspector, live Decision Trace. | Query across 3 linked files (Policy + Annexure + Amendment); verify accurate synthesis, conflict callout, clickable multi-file citations, and 100% honest "Not Found" on out-of-scope questions. |
| **Phase 3: Automated Eval Harness** | Quality Benchmarks & A/B Comparison | Golden Test Dataset manager (4 categories), rate-limit-safe Eval runner, 5-metric Scorecard, Baseline vs. Provena A/B comparison, Failed Case Inspector. | Run 30+ real test cases; produce a complete benchmark proving measurable gains over Basic RAG. |
| **Phase 4: Multi-Provider, Polish & Demo** | BYOK, Auto-Fallback & Portfolio Readiness | Multi-provider settings + Test Connection, automatic rate-limit fallback, Markdown/PDF report export, pre-loaded Demo Workspace, 60-second demo video. | Simulate a rate limit and verify seamless failover; complete an end-to-end live demo at \$0 cost. |

---

## 10. Definition of Done & Resume / Interview Positioning

### Final Acceptance Checklist (Definition of Done)
1. A 50+ page **mixed (digital + scanned + table-heavy) PDF** uploads, processes with live progress, and displays clean Markdown in the Side-by-Side Inspector.
2. **Multiple linked documents** (Main Policy + Annexure + Newer Amendment) are accurately cross-checked, displaying explicit conflict/update alerts and clickable page citations for every file.
3. Exact code and scanned table queries return accurate figures with verifiable page highlights.
4. Out-of-scope / unanswerable questions return a **100% honest "Not Found"** response with zero hallucination.
5. The **Evaluation Dashboard** displays real benchmark scores across 30+ test cases comparing Basic RAG vs. Provena.
6. The entire platform runs smoothly on **\$0 free-tier providers with automatic fallback**, while supporting BYOK for any major AI provider.

### How to Position Provena on Your Resume & in Interviews
* **Provena — End-to-End Document Intelligence & Verification Platform:** Engineered a smart page-level ingestion pipeline capable of parsing digital, scanned, bilingual, and table-heavy documents with side-by-side verification.
* **Multi-Document Agentic Reasoning:** Designed Hybrid Search + Reranking combined with Multi-Hop Cross-Document Reasoning, Conflict/Amendment Detection, and a Strict Abstain Policy to eliminate hallucinations.
* **Measurable AI Quality (Evals):** Built an Automated Evaluation Harness measuring Retrieval Recall, Faithfulness, Answer Correctness, Abstain Accuracy, and Latency across 30+ test cases—proving measurable gains over baseline RAG.
* **Production Reliability at \$0 Cost:** Architected a provider-agnostic BYOK and automatic rate-limit fallback system with full Decision Trace and cost observability.