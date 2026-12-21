# Provena — Build Progress & Session Continuity Log

> **Single Source of Truth (Architecture):** [implementation.md](file:///g:/programming/provena/implementation.md)  
> **Single Source of Truth (Product):** [provena_complete_product_requirements_document_prd.md](file:///g:/programming/provena/provena_complete_product_requirements_document_prd.md)  
> **Sequential Execution Playbook:** [prompt.md](file:///g:/programming/provena/prompt.md)  
> **Active Branch:** `main` (local-only; zero `git push`)

---

## Project Overview

**Provena** is a production-grade, provider-agnostic document intelligence, multi-document cross-checking, and automated evaluation platform grounded strictly in user-uploaded documents. Every factual claim traces back to verifiable source pages via clickable inline citations, a dual-tab Inspector (Source Inspector + live Decision Trace), and an automated Evaluation Harness quantifying Retrieval Recall, Faithfulness, Answer Correctness, Abstain Accuracy, Latency, and Cost.

- **Architecture:** Strict decoupled monorepo (`backend/` Python 3.12+ / FastAPI / SQLAlchemy 2.x async / Alembic + `frontend/` Next.js 16 App Router / React 19 / TypeScript strict / Tailwind CSS v4 / shadcn/ui). Zero shared runtime code; synchronized exclusively via OpenAPI 3.1 snapshot and SSE JSON Schema (`contracts/`).
- **Dual-Environment Target:** `Local Docker` ↔ `Neon Managed Postgres (pgvector halfvec + FTS + pg_trgm) & Neon 5 GB S3 Object Storage + Render Free + Vercel Hobby` (cardless `$0` primary cloud target; optional Cloudflare R2 override if egress > 5 GB/mo).
- **Delivery Plan:** **34 Phases** (`P01`–`P34`) executed across **36 Sequential Prompts** (`Prompt 00`–`Prompt 35`), organized into `PRE-PHASE`, Track 0 (`[FOUNDATION]`), Track 1 (`[BACKEND]`), `FRONTEND-INIT`, Track 2 (`[FRONTEND]`), and Track 3 (`[INTEGRATION]`).

---

## Environment & Toolchain Baseline

*Captured on `2026-12-22` (local time `+06:00`) on Windows (`PowerShell 5.1`).*

| Tool / Component | Status | Exact Version / Detail | Binary Path / Source | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `git` | `PRESENT` | `git version 2.55.0.windows.5` | `C:\Program Files\Git\cmd\git.exe` | Local repo initialized on `main` (`git init -b main`) |
| `uv` | `INSTALLED` | `uv 0.14.0 (5fa93ac02 2026-12-17 x86_64-pc-windows-msvc)` | `C:\Users\rootx\AppData\Local\Microsoft\WinGet\Packages\astral-sh.uv_Microsoft.Winget.Source_8wekyb3d8bbwe\uv.exe` | Installed via `winget` (`astral-sh.uv`). Parent IDE process `PATH` predated install; refresh `$env:Path` from Machine+User or open a new terminal to invoke `uv` directly. |
| `uv`-managed Python `3.12` | `INSTALLED` | `cpython-3.12.16-windows-x86_64-none` | `C:\Users\rootx\AppData\Roaming\uv\python\cpython-3.12.16-windows-x86_64-none\python.exe` | Target interpreter for `backend/.venv`. Note: `uv` warned that unmanaged `C:\Users\rootx\.local\bin\python3.12.exe` (`Python 3.12.16`) already exists and was left untouched (do not pass `--force`). |
| Host `py` launcher | `PRESENT` (avoid) | `Python 3.15.2` | `C:\Users\rootx\AppData\Local\Microsoft\WindowsApps\py.exe` | **Do NOT use** for Provena (`backend/` requires Python `3.12` via `uv`). |
| Host `python` alias | `STUB` (avoid) | Microsoft Store execution alias (`Python was not found`) | `C:\Users\rootx\AppData\Local\Microsoft\WindowsApps\python.exe` | **Do NOT use**; always invoke Python via `uv run` inside `backend/`. |
| `node` | `PRESENT` | `v24.21.0` | `C:\Users\rootx\AppData\Local\Author Software\nvm\.nodejs\node.exe` | Managed via nvm |
| `npm` | `PRESENT` | `11.19.0` | `C:\Users\rootx\AppData\Local\Author Software\nvm\.nodejs\npm.exe` | Required lockfile tool (`frontend/package-lock.json`) |
| `docker` CLI | `PRESENT` | `Docker version 29.10.2, build 57d3ebd` | `C:\Users\rootx\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe` | Ready for `P02` |
| `docker compose` | `PRESENT` | `Docker Compose version v5.8.1` | Docker Desktop plugin | Compose v2 CLI available |
| Docker Daemon (`docker info`) | `RUNNING` (at final probe) | Server `29.10.2` (`exit=0`) | `npipe:////./pipe/dockerDesktopLinuxEngine` | Was **stopped** (`exit=1`, named pipe absent) during initial read-only planning probe, then **running** at final verification probe. Ensure Docker Desktop stays running before `P02`. |
| Git Bash | `PRESENT` | `Test-Path` = `True` | `C:\Program Files\Git\bin\bash.exe` | Available when POSIX bash scripts are explicitly needed |
| `winget` | `PRESENT` | `v1.30.320` | `C:\Users\rootx\AppData\Local\Microsoft\WindowsApps\winget.exe` | Used to install `astral-sh.uv` |
| `semgrep` | `ABSENT` | Not installed | — | Optional static-analysis CLI |
| `codeql` | `ABSENT` | Not installed | — | Optional SAST CLI |
| `openssl` | `ABSENT` | Not installed | — | Use PowerShell/Python `secrets` / `cryptography` instead |
| `gh` | `ABSENT` | Not installed | — | Not needed (strictly local commits; zero `git push`) |
| Repository root `.venv` | `ABSENT` (enforced) | `Test-Path 'g:\programming\provena\.venv'` = `False` | — | Must remain `False` across all phases |

---

## Global Policies

1. **Repo-Local Git Identity Only:** Set via `--local` (`user.name = "cyphex-0"`, `user.email = "contact.makhdum@gmail.com"`). **Never** modify `--global` Git config. Default branch is `main`.
2. **Atomic Local Commits & Zero Push:** Stage explicit file paths only (never blind `git add -A`). Verify `git status` and ensure zero `.env`, secret, key, or `config.local` files are staged. **Strictly never run `git push`.**
3. **Strict Python Isolation (`backend/.venv` Only):** Install project packages **only** inside `g:\programming\provena\backend\.venv` starting in `P01`, pinned via `backend/.python-version` (`3.12`) and managed exclusively via `uv add` / `uv sync` / `uv run` run from `backend/`. **Never** create `.venv` in the repository root (`g:\programming\provena\`) and **never** install project packages into global/system Python.
4. **Windows PowerShell 5.1 & Git Bash Rules:** Use PowerShell 5.1 syntax (`;`, check `$LASTEXITCODE`; never `&&`, `||`, `grep`, or `openssl`). Git Bash is available at `C:\Program Files\Git\bin\bash.exe` for scripts requiring POSIX shell syntax.
5. **Quota-Safe Manual Browser Check Rule:** Do **NOT** launch interactive browser automation or screenshot tools during phases unless a prompt explicitly authorizes headless CLI verification (e.g., `P31`).
6. **Strict Layer Separation:** Track 0 (`P01`–`P03`) = Foundation only; Track 1 (`P04`–`P19`) = 100% Python backend; `FRONTEND-INIT` (`Prompt 20`) = `PRODUCT.md` only; Track 2 (`P20`–`P29`) = 100% Next.js frontend; Track 3 (`P30`–`P34`) = Full-stack integration & audits. Never mix backend and frontend edits inside one single-layer phase.
7. **Tooling & Contract Overrides:**
   - Backend type checker: `mypy` (`strict = true` targeting `src/provena`, per `implementation.md §2.1`) — do **not** replace with `ty`.
   - Frontend package manager: `npm` with committed `frontend/package-lock.json` — never `pnpm` or `yarn`.
   - Zero hardcoded model IDs, pricing rates, provider URLs, quota constants, or document counts inside `backend/src/` or `frontend/src/`.
   - Preserve `.impeccable/` in Git; ignore **only** `.impeccable/config.local.json`.
   - Never commit `gemini-2.5-*` or retired Groq Llama models into default catalogs.

---

## Deferred External Inputs Checklist

- [ ] **Docker Desktop running before `P02`:** Verify `docker info` exits `0` before running `docker compose build` / `up` in `P02` (was stopped during initial planning probe, running at final `Prompt 00` probe).
- [ ] **Target Neon region `pgvector` `extversion` (before `P02`):** Query `SELECT extversion FROM pg_extension WHERE extname = 'vector';` (or verify `0.8.x` vs `1.0.0` in target Neon region) before locking `pgvector/pgvector:<neon-matched-tag>-pg17` in `docker-compose.yml`.
- [ ] **Live AI Provider API Keys (before `P12` live OCR benchmark, `P18` live eval, and `P33` cloud cutover):** Google AI Studio, OpenRouter, Groq, Cloudflare Workers AI, optional Jina / Cohere. Run `backend/scripts/verify_catalog.py` live against real accounts before benchmarking or cutover.
- [ ] **Cloud Deployment Credentials (before `P33`):**
  - Neon project: `DATABASE_URL` (pooled `-pooler`), `DATABASE_URL_DIRECT` (unpooled), Neon Object Storage S3 endpoint/bucket/credentials (path-style regional endpoint).
  - Render Free backend env vars (`BYOK_KEK_KEYS`, `BYOK_ACTIVE_KEK_VERSION`, `BYOK_FINGERPRINT_KEY`, `ASSET_URL_SIGNING_KEY`, `INTERNAL_WAKEUP_TOKEN`, `PUBLIC_BACKEND_ORIGIN`, CORS).
  - Vercel Hobby frontend env vars (`NEXT_PUBLIC_API_BASE_URL`, `NEXT_PUBLIC_AUTH_TRANSPORT=bearer`, `NEXT_PUBLIC_UPLOAD_STRATEGY=presigned_s3`, `NEXT_PUBLIC_S3_ORIGIN`).
  - Cloudflare Turnstile Free site key + secret key (`TURNSTILE_MODE=optional` on uncached custom Demo queries).
- [ ] **Optional Cloudflare R2 S3 credentials:** Only required if Neon project egress exceeds 5 GB/mo free tier (env-swap only).

---

## Phase Tracker (`Prompt 00`–`Prompt 35`)

| Prompt | Phase ID | Layer Tag | Title | Status | Commit(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `Prompt 00` | `PRE-PHASE` | `[PRE-PHASE]` | Git Init (`--local`), Global `uv` + Python 3.12, Toolchain Verification & `progress.md` Bootstrap | `DONE` | `adf330e` (baseline); Commit 2 lands `progress.md` |
| `Prompt 01` | `P01` | `[FOUNDATION]` | Monorepo Scaffolding, Tooling & Quality Gates | `PENDING` | — |
| `Prompt 02` | `P02` | `[FOUNDATION]` | Dual-Environment Docker Compose, `docker-compose.memtest.yml` & Env Configuration Templates | `PENDING` | — |
| `Prompt 03` | `P03` | `[FOUNDATION]` | Master API Contract, SSE Schemas (`jsonschema`) & Repo Conventions | `PENDING` | — |
| `Prompt 04` | `P04` | `[BACKEND]` | Core Configuration, Redacted Logging, Error Envelope, SSRF-Safe HTTP & Catalog Gate | `PENDING` | — |
| `Prompt 05` | `P05` | `[BACKEND]` | Dual-URL Async DB Engine, Neon Sanitizer & Full 26-Table Alembic Schema | `PENDING` | — |
| `Prompt 06` | `P06` | `[BACKEND]` | Object Storage Abstraction, Dual-Mode Auth, App Bootstrap (`main.py`/`api/router.py`), Health & Workspace Isolation | `PENDING` | — |
| `Prompt 07` | `P07` | `[BACKEND]` | BYOK Envelope Encryption, AAD `rebind_credential_owner`, Provider Settings API & Test Connection | `PENDING` | — |
| `Prompt 08` | `P08` | `[BACKEND]` | Unified Multi-Provider `ModelRouter`, Token-Budget Gating & Cooldown Circuit Breaker | `PENDING` | — |
| `Prompt 09` | `P09` | `[BACKEND]` | 7-Layer Demo Quota Protection, Cloudflare Turnstile & Static-Fixture Canonical Demo Seed CLI | `PENDING` | — |
| `Prompt 10` | `P10` | `[BACKEND]` | Upload Validation, Preflight, Version Conflict & Document Library API | `PENDING` | — |
| `Prompt 11` | `P11` | `[BACKEND]` | Smart Ingestion A: Isolated Digital Parser, Bijoy/Broken-CMap Detector & Cross-Page Table Stitcher | `PENDING` | — |
| `Prompt 12` | `P12` | `[BACKEND]` | Smart Ingestion B: Bilingual Vision Parsing, Chart Crops & Quota Pacer | `PENDING` | — |
| `Prompt 13` | `P13` | `[BACKEND]` | Durable Job Runner, End-to-End Pipeline, Chunker, Vector Indexing, `/internal/wakeup` & Ingestion SSE | `PENDING` | — |
| `Prompt 14` | `P14` | `[BACKEND]` | Hybrid Search, Multi-Doc Diversity Rule, Optional Reranking & Basic Vector Baseline Pipeline | `PENDING` | — |
| `Prompt 15` | `P15` | `[BACKEND]` | Agentic Brain, Multi-Doc Cross-Check, Conflict Matrix & Deterministic Citation Verifier | `PENDING` | — |
| `Prompt 16` | `P16` | `[BACKEND]` | Chat Workbench REST API, Live SSE Stream & Cooperative Cancellation | `PENDING` | — |
| `Prompt 17` | `P17` | `[BACKEND]` | Side-by-Side Document Inspector APIs & Subprocess Markdown / WeasyPrint PDF Exporter (`jinja2`) | `PENDING` | — |
| `Prompt 18` | `P18` | `[BACKEND]` | Automated Evaluation Harness, Resumable Runner & A/B Compare API | `PENDING` | — |
| `Prompt 19` | `P19` | `[BACKEND]` | Complete Backend Verification Suite & OpenAPI Snapshot Freeze | `PENDING` | — |
| `Prompt 20` | `FRONTEND-INIT` | `[TRANSITION / FRONTEND-INIT]` | Track 1→2 Transition: `impeccable init` (`PRODUCT.md` Only — NO `DESIGN.md`) | `PENDING` | — |
| `Prompt 21` | `P20` | `[FRONTEND]` | `impeccable new-work` Direction Contract, Design System, Tokens, CSP Proxy & UI Primitives | `PENDING` | — |
| `Prompt 22` | `P21` | `[FRONTEND]` | Typed API Client, Streaming SSE Engine, Dual Upload, Zod Schemas & State Stores | `PENDING` | — |
| `Prompt 23` | `P22` | `[FRONTEND]` | Persistent App Shell, Navigation, Workspace Switcher & Chat History | `PENDING` | — |
| `Prompt 24` | `P23` | `[FRONTEND]` | Screen 1: Landing / Pre-Loaded Demo Workspace | `PENDING` | — |
| `Prompt 25` | `P24` | `[FRONTEND]` | Screen 2A: Analytical Chat Workbench Center Pane & Export Modal | `PENDING` | — |
| `Prompt 26` | `P25` | `[FRONTEND]` | Screen 2B: Right Dual-Tab Inspector Pane (Source Inspector & Decision Trace) | `PENDING` | — |
| `Prompt 27` | `P26` | `[FRONTEND]` | Screen 3: Document Library, Live Processing Queue & Version Conflict UX | `PENDING` | — |
| `Prompt 28` | `P27` | `[FRONTEND]` | Screen 4: Side-by-Side Document Inspector (`react-pdf` + Synced Markdown) | `PENDING` | — |
| `Prompt 29` | `P28` | `[FRONTEND]` | Screen 5: Automated Evaluation Dashboard & A/B Comparison | `PENDING` | — |
| `Prompt 30` | `P29` | `[FRONTEND]` | Screen 6: Provider/BYOK Settings, `impeccable document` (`DESIGN.md`) & Complete Track 2 Frontend QA Suite | `PENDING` | — |
| `Prompt 31` | `P30` | `[INTEGRATION]` | Live Docker Full-Stack Wiring & Contract Parity Verification | `PENDING` | — |
| `Prompt 32` | `P31` | `[INTEGRATION]` | End-to-End PRD User Journeys 1–8 & Error/Edge-Case Matrix (Headless Playwright CLI) | `PENDING` | — |
| `Prompt 33` | `P32` | `[INTEGRATION]` | Security, Multi-User Isolation, 7-Layer Demo Abuse, 512 MB RAM & `$0` Cost Audit | `PENDING` | — |
| `Prompt 34` | `P33` | `[INTEGRATION]` | Neon Cloud + Object Storage + Render + Vercel Staging Dry-Run (Env-Only Cutover) | `PENDING` | — |
| `Prompt 35` | `P34` | `[INTEGRATION]` | Final DoD Sign-Off, Operational Runbooks & Portfolio Deliverables | `PENDING` | — |

---

## Prompt 00 — Pre-Phase Bootstrap

- **Status:** `DONE`
- **Date:** `2026-12-22` (`+06:00`)
- **Layer:** `[PRE-PHASE]`
- **Files Created:**
  - `g:\programming\provena\progress.md` (this file — lands in Commit 2)
- **Baseline Files Tracked (Unmodified, Committed in Commit 1):**
  - `implementation.md`
  - `provena_complete_product_requirements_document_prd.md`
  - `prompt.md`
  - `skills-lock.json`
  - `.agents/` (449 files across 27 installed skills; secret/config scan confirmed zero `.env`, `config.local`, `.pem`, `.key`, `.pfx`, or credential files)
- **Files Not Touched / Not Created (Verified):**
  - Zero edits to `implementation.md`, `provena_complete_product_requirements_document_prd.md`, `prompt.md`, `skills-lock.json`, or `.agents/skills/`.
  - Global Git config (`--global`) untouched (`cyphex-0` / `contact.makhdum@gmail.com`).
  - No `backend/`, `frontend/`, root `.venv`, `pyproject.toml`, `package.json`, Dockerfiles, or application source code created.
  - Zero browser automation / screenshot tools invoked.
  - Zero `git push` executed.

### Locked Toolchain Summary
- **Git:** `git version 2.55.0.windows.5` (`main` branch; local identity `cyphex-0` / `contact.makhdum@gmail.com`)
- **uv:** `uv 0.14.0 (5fa93ac02 2026-12-17 x86_64-pc-windows-msvc)` via `winget` (`astral-sh.uv`)
- **Python (uv-managed):** `cpython-3.12.16-windows-x86_64-none` (`C:\Users\rootx\AppData\Roaming\uv\python\cpython-3.12.16-windows-x86_64-none\python.exe`; host `py` is `Python 3.15.2`, pre-existing unmanaged `C:\Users\rootx\.local\bin\python3.12.exe` is `Python 3.12.16` and was left untouched)
- **Node / npm:** `v24.21.0` / `11.19.0`
- **Docker / Compose:** `Docker version 29.10.2, build 57d3ebd` / `Docker Compose version v5.8.1` (daemon Server `29.10.2` running at final probe; was stopped during initial planning probe)
- **Git Bash:** `C:\Program Files\Git\bin\bash.exe` (`True`)
- **winget:** `v1.30.320`
- **Missing Optional CLIs:** `semgrep` (`ABSENT`), `codeql` (`ABSENT`), `openssl` (`ABSENT`), `gh` (`ABSENT`)

### Verification Command Outputs (Captured Live)
```text
git rev-parse --is-inside-work-tree: true
git branch --show-current: main
git config --local user.name: cyphex-0
git config --local user.email: contact.makhdum@gmail.com
git --version: git version 2.55.0.windows.5
uv --version: uv 0.14.0 (5fa93ac02 2026-12-17 x86_64-pc-windows-msvc)
uv source: C:\Users\rootx\AppData\Local\Microsoft\WinGet\Packages\astral-sh.uv_Microsoft.Winget.Source_8wekyb3d8bbwe\uv.exe
uv python list --only-installed:
  cpython-3.15.2-windows-x86_64-none     C:\Users\rootx\AppData\Local\Python\pythoncore-3.15-64\python.exe
  cpython-3.15.2-windows-x86_64-none     C:\Users\rootx\AppData\Local\Python\bin\python3.exe
  cpython-3.15.2-windows-x86_64-none     C:\Users\rootx\AppData\Local\Python\bin\python3.15.exe
  cpython-3.15.2-windows-x86_64-none     C:\Users\rootx\AppData\Local\Python\bin\python.exe
  cpython-3.12.16-windows-x86_64-none    C:\Users\rootx\AppData\Roaming\uv\python\cpython-3.12.16-windows-x86_64-none\python.exe
  cpython-3.12.16-windows-x86_64-none    C:\Users\rootx\.local\bin\python3.12.exe
  cpython-3.12.16-windows-x86_64-none    C:\Users\rootx\AppData\Roaming\uv\python\cpython-3.12.16-windows-x86_64-none\python.exe
py --version: Python 3.15.2
node --version; npm --version: v24.21.0 / 11.19.0
docker --version; docker compose version: Docker version 29.10.2, build 57d3ebd / Docker Compose version v5.8.1
docker info --format '{{.ServerVersion}}': 29.10.2 (docker_info_exit=0)
Test-Path 'C:\Program Files\Git\bin\bash.exe': True
winget --version: v1.30.320
semgrep: ABSENT | codeql: ABSENT | openssl: ABSENT | gh: ABSENT
Test-Path 'g:\programming\provena\.venv': False
secret_scan_complete (zero .env / config.local / .pem / .key / .pfx files found)
```
*(Note: `Test-Path 'g:\programming\provena\progress.md'` was `False` before this file was created and is verified `True` alongside `git status` and `git log` prior to Commit 2.)*

### Atomic Local Commits
- **Commit 1:** `adf330e` (`adf330ed1a88ad5705cf3c86bfc106c08312f1c4`) — `chore(repo): track baseline specs, playbook, and skills lock`
  - Staged explicitly: `implementation.md`, `provena_complete_product_requirements_document_prd.md`, `prompt.md`, `skills-lock.json`, `.agents/`.
- **Commit 2:** `progress.md` itself lands in Commit 2 with message `docs(progress): initialize progress log with toolchain baseline` (SHA visible in `git log`; intentionally not self-referenced here).

### Handoff Notes for `Prompt 01` (`P01`)
1. **Strict `backend/.venv` Isolation:** Run **all** `uv` commands strictly inside `g:\programming\provena\backend`. Pin `backend/.python-version` to `3.12` and verify `backend/.venv` uses `Python 3.12.16` (NOT host `py` `3.15.2`). Keep `Test-Path 'g:\programming\provena\.venv'` = `False`. Note that if a subshell predates the `winget` install of `uv`, refresh `$env:Path` from Machine+User scopes first.
2. **`.gitignore` Carve-Out:** Do **NOT** blanket-ignore `.impeccable/` — ignore **only** `.impeccable/config.local.json` so `PRODUCT.md`, `DESIGN.md`, surface briefs, and shared `.impeccable/config.json` remain trackable.
3. **Backend Tooling Override:** Configure `mypy` (`strict = true` targeting `src/provena`, per `implementation.md §2.1`) — do **not** replace it with `ty`. Include `fastapi` + `uvicorn[standard]` (not `fastapi[standard]`), `starlette>=0.49.1` (CVE-2025-62727 Range DoS fix), `jinja2`, and `jsonschema`.
4. **Frontend Lockfile & Standalone Build:** Use **`npm`** so `frontend/package-lock.json` is generated (never `pnpm` or `yarn`). Set `output: "standalone"` and top-level `turbopack: { resolveAlias: { canvas: "./empty-module.ts" } }` (never deprecated `experimental.turbo`) in `frontend/next.config.ts`.
5. **Ahead of `P02`:** Keep Docker Desktop running and verify the target Neon region's `pgvector` `extversion` (`0.8.x` vs `1.0.0`) before pinning `pgvector/pgvector:<tag>-pg17` in `docker-compose.yml`.
