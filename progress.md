# Provena — Build Progress & Session Continuity Log

> **Single Source of Truth (Architecture):** [implementation.md](file:///g:/programming/provena/implementation.md)  
> **Single Source of Truth (Product):** [provena_complete_product_requirements_document_prd.md](file:///g:/programming/provena/provena_complete_product_requirements_document_prd.md)  
> **Sequential Execution Playbook:** [prompt.md](file:///g:/programming/provena/prompt.md)  
> **Active Branch:** `main` (tracks `origin`: `https://github.com/cyphex-0/provena.git`; future phases remain strictly local atomic commit-only — never auto-push unless explicitly requested)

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
2. **Atomic Local Commits & Zero Auto-Push:** Stage explicit file paths only (never blind `git add -A`). Verify `git status` and ensure zero `.env`, secret, key, or `config.local` files are staged. Keep all future phases strictly **local atomic commit-only** — **never auto-push** unless the user explicitly asks. Remote `origin` is configured at `https://github.com/cyphex-0/provena.git` (initial push of `main` through `f23fbfb` performed on explicit user request on `2026-12-22`).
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

- [x] **Docker Desktop running before `P02`:** Verified `Server Version: 29.10.2` during `P02` builds and Postgres extension checks.
- [x] **Target Neon `pgvector` `extversion` (docs check for `P02`, live check in `P33`):** No `provena` project exists yet in `aws-ap-southeast-1`; Neon's live docs (`neon.com/docs/extensions/pg-extensions`) confirm `pgvector` `0.8.7` across Postgres 14–19, `pg_trgm` `1.6`, and `citext` `1.6` (PG17) / `1.8` (PG18–19). Pinned `pgvector/pgvector:0.8.7-pg17` locally; **re-verify live `pg_version` (select PG17 at creation; Neon defaults new projects to PG18) and `SELECT extversion FROM pg_extension WHERE extname = 'vector';` in `P33`.**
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
| `Prompt 01` | `P01` | `[FOUNDATION]` | Monorepo Scaffolding, Tooling & Quality Gates | `DONE` | `dfc9ba3`, `cacfee8`, `549faa2` (+ Commit 4 `progress.md`) |
| `Prompt 02` | `P02` | `[FOUNDATION]` | Dual-Environment Docker Compose, `docker-compose.memtest.yml` & Env Configuration Templates | `DONE` | `da774bf`, `cabce03`, `49260e7`, `4ea3c53` (+ Commit 5 `progress.md`) |
| `Prompt 03` | `P03` | `[FOUNDATION]` | Master API Contract, SSE Schemas (`jsonschema`) & Repo Conventions | `DONE` | `c839372`, `081bf53` (+ Commit 3 `progress.md`) |
| `Prompt 04` | `P04` | `[BACKEND]` | Core Configuration, Redacted Logging, Error Envelope, SSRF-Safe HTTP & Catalog Gate | `DONE` | `42d3db2`, `de91365`, `72f9cd4`, `2aa2d1d`, `54790b3` (+ Commit 6 `progress.md`) |
| `Prompt 05` | `P05` | `[BACKEND]` | Dual-URL Async DB Engine, Neon Sanitizer & Full 26-Table Alembic Schema | `DONE` | `48044ba`, `197794a`, `2eae56d`, `5d97348` (+ Commit 5 `progress.md`) |
| `Prompt 06` | `P06` | `[BACKEND]` | Object Storage Abstraction, Dual-Mode Auth, App Bootstrap (`main.py`/`api/router.py`), Health & Workspace Isolation | `DONE` | `ce4c58b`, `52c0e19`, `cd7227e`, `1a6c5b9`, `5d0fa2d`, `7a9b88a` (+ Commit 7 `progress.md`) |
| `Prompt 07` | `P07` | `[BACKEND]` | BYOK Envelope Encryption, AAD `rebind_credential_owner`, Provider Settings API & Test Connection | `DONE` | `4fb7dd9`, `d46fe63`, `67d65f6`, `f76d01a` (+ Commit 5 `progress.md`) |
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

---

## Prompt 01 — P01 Monorepo Scaffolding, Tooling & Quality Gates

- **Status:** `DONE`
- **Date:** `2026-12-22` (`+06:00`)
- **Layer:** `[FOUNDATION]`
- **Summary:** Initialized the decoupled dual-directory monorepo (`backend/`, `frontend/`, `contracts/`, `docs/`) matching `implementation.md §3` with bare quality gates, strict `backend/.venv` Python `3.12` isolation, locked `npm` dependency resolution (`frontend/package-lock.json`), standalone Turbopack Next.js `16` configuration, and empty JSON catalog scaffolds. Zero application routes, ORM models, migrations, Dockerfiles, contracts, design tokens, or UI screens were created.

### Exact Files Created / Modified
- **Root & Skeleton (`dfc9ba3`):**
  - `.gitignore` (excludes `.env`, `.env.*` except `!.env.*.example`, BYOK secrets/keys, `data/`, `*.storage`, Python virtualenvs/caches, `node_modules/`, `.next/`, `out/`, `.vercel/`, `npm-debug.log*`, `playwright-report/`, `test-results/`, temp/upload artifacts, OS cruft, and **only** `.impeccable/config.local.json`)
  - `contracts/.gitkeep`
  - `docs/.gitkeep`
- **Backend (`cacfee8`):**
  - `backend/.python-version` (`3.12`)
  - `backend/pyproject.toml` (`uv_build`, `requires-python = ">=3.12"`, runtime deps + `[dependency-groups] dev`, `[tool.ruff]`, `[tool.mypy]`, `[tool.pytest.ini_options]`; removed unused `[project.scripts]` `provena:main` generated by `uv init --package`)
  - `backend/uv.lock`
  - `backend/src/provena/__init__.py` (0-byte empty package marker, verified no UTF-8 BOM)
  - `backend/config/provider_catalog.json` (valid empty JSON schema scaffold; zero hardcoded model IDs)
  - `backend/config/pricing_catalog.json` (valid empty JSON schema scaffold; zero hardcoded model IDs)
  - `backend/scripts/.gitkeep`
  - `backend/alembic/versions/.gitkeep`
  - `backend/seed/demo_corpus/.gitkeep`
  - `backend/tests/unit/.gitkeep`, `backend/tests/integration/.gitkeep`, `backend/tests/contract/.gitkeep`
- **Frontend (`549faa2`):**
  - `frontend/package.json`, `frontend/package-lock.json` (`npm` locked; zero `pnpm`/`yarn` files)
  - `frontend/next.config.ts` (`output: "standalone"`, preserved `@tailwindcss/turbopack` `turbopack.rules`, added top-level `turbopack.resolveAlias: { canvas: "./empty-module.ts" }`)
  - `frontend/empty-module.ts`
  - `frontend/tsconfig.json` (`strict: true`), `frontend/eslint.config.mjs`
  - `frontend/.prettierrc.json`, `frontend/.prettierignore`
  - `frontend/vitest.config.ts`, `frontend/playwright.config.ts`
  - `frontend/src/app/layout.tsx`, `frontend/src/app/globals.css`, `frontend/src/app/page.tsx`, `frontend/src/app/favicon.ico`
  - `frontend/public/.gitkeep` (starter `*.svg` files removed so `public/` stays tracked cleanly for `P02` Dockerfile `COPY`)
  - `frontend/src/tests/unit/.gitkeep`, `frontend/src/tests/e2e/.gitkeep`, `frontend/src/tests/a11y/.gitkeep`
  - `frontend/AGENTS.md` (retained per Next.js 16.5 auto-generation note so `next dev` does not re-dirty the tree), `frontend/README.md`
  - Consolidated and removed redundant `frontend/.gitignore` (root `.gitignore` is single source of truth)
- **Progress Log (Commit 4):**
  - `progress.md` (updated tracker + appended this section)

### Locked Key Dependency Versions
- **Backend (`backend/uv.lock`, `backend/.venv`, zero GPU/CUDA/PyTorch wheels):**
  - `python`: `3.12.16` (`cpython-3.12.16-windows-x86_64-none`)
  - `fastapi`: `0.168.4` (`uvicorn[standard]` `0.58.0`, `python-multipart` `0.0.37`)
  - `starlette`: `1.11.2` (`>=0.49.1` CVE-2025-62727 Range DoS fix satisfied)
  - `sqlalchemy`: `2.1.10` (`asyncpg` `0.32.0`, `alembic` `1.20.1`, `pgvector` `0.5.1`)
  - `pydantic`: `2.14.4` (`pydantic-settings` `2.16.4`)
  - `jinja2`: `3.1.6`
  - `jsonschema`: `4.26.0`
  - Other core runtime libs: `cryptography` `51.0.1`, `argon2-cffi` `25.1.0`, `httpx` `0.29.0`, `structlog` `26.1.0`, `boto3` `1.45.6`, `pypdfium2` `5.16.0`, `pdfplumber` `0.11.11`, `pillow` `13.0.0`, `charset-normalizer` `3.5.3`, `tiktoken` `0.14.0`, `regex` `2026.12.19`, `weasyprint` `70.0`, `markdown-it-py` `4.4.0`, `nh3` `0.3.8`
  - Dev group: `ruff` `0.17.8`, `mypy` `2.5.0`, `pytest` `9.2.0`, `pytest-asyncio` `1.5.0`, `respx` `0.23.1`, `hypothesis` `6.177.1`
- **Frontend (`frontend/package-lock.json`, `npm`):**
  - `next`: `16.5.3`
  - `react`: `19.3.1` (`react-dom`: `19.3.1`)
  - `typescript`: `5.9.3` (`@types/node`: `24.19.5`)
  - `tailwindcss`: `4.3.3` (`@tailwindcss/turbopack`: `4.3.3`)
  - QA/Test devDeps: `eslint` `10.17.0` (`eslint-config-next` `16.5.3`), `prettier` `3.10.3`, `vitest` `5.1.2`, `@vitejs/plugin-react` `6.3.1`, `@testing-library/react` `16.3.3`, `@testing-library/jest-dom` `8.0.0`, `jsdom` `31.3.0`, `@playwright/test` `1.66.1`

### Directory & Tooling Notes
- **`.impeccable/` `.gitignore` carve-out:** Ignores **only** `.impeccable/config.local.json`; verified `.impeccable/config.json`, `.impeccable/PRODUCT.md`, and `.impeccable/DESIGN.md` are NOT ignored (`exit=1` from `git check-ignore -q`).
- **Python isolation:** Strictly `g:\programming\provena\backend\.venv` (`Test-Path 'g:\programming\provena\.venv'` = `False`); `mypy` (`strict = true` targeting `src/provena`) used instead of `ty`; `CPY001` added to `[tool.ruff.lint] ignore` alongside `D`, `COM812`, `ISC001`, `ANN401`, `TD002`, `TD003`, `FIX002` under `select = ["ALL"]`.
- **Optional `PyJWT` omitted / `python-multipart` included:** Opaque SHA-256 DB tokens are primary per `implementation.md §2.1`; `python-multipart` supports `direct_backend` uploads without `fastapi[standard]`.
- **Frontend `next.config.ts` & Next.js 16.5.3 details:** Uses `output: "standalone"` and top-level `turbopack.resolveAlias: { canvas: "./empty-module.ts" }` while preserving `@tailwindcss/turbopack` in `turbopack.rules` for `*.css`. `cacheComponents` / `partialPrefetching` defaults were omitted from `next.config.ts` so `P20`'s dynamic per-request CSP nonce (`await headers()`) can be wired cleanly without surprise static-boundary conflicts. `@types/node` bumped from `^20` to `^24` (matching Node `v24.21.0`) to resolve `vitest@5.1.2`'s optional peer requirement cleanly without `--legacy-peer-deps`.
- **PowerShell 5.1 BOM fix:** Initial `Set-Content -Encoding UTF8` wrote a 3-byte BOM to `backend/src/provena/__init__.py`; reset via `[System.IO.File]::WriteAllBytes(..., @())` and verified `init_py_bytes 0`.
- **No browser automation / no Playwright browser downloads / zero `git push`.**

### Verification Commands & Pass Outputs (Captured Live)
```text
Backend (inside g:\programming\provena\backend, PATH refreshed for uv):
  uv sync                                -> Resolved 90 packages; uv_sync_exit=0
  uv run ruff check src tests            -> All checks passed!; ruff_check_exit=0 (after ignoring CPY001)
  uv run ruff format --check src tests   -> 1 file already formatted; ruff_format_exit=0
  uv run mypy src/provena                -> Success: no issues found in 1 source file; mypy_exit=0
  uv run python -c "import sys, fastapi, sqlalchemy, pydantic, jinja2, jsonschema, starlette, provena; ..."
                                         -> python 3.12.16 (main, Dec 15 2026, 20:46:48) [MSC v.1944 64 bit (AMD64)]
                                            fastapi 0.168.4 | starlette 1.11.2 | sqlalchemy 2.1.10
                                            pydantic 2.14.4 | jinja2 3.1.6 | jsonschema 4.26.0
                                            py_import_exit=0
  catalog JSON parse check               -> catalog_json_ok; catalog_exit=0
  __init__.py byte check                 -> init_py_bytes 0

Frontend (inside g:\programming\provena\frontend):
  npm run lint                           -> lint_exit=0
  npx tsc --noEmit                       -> tsc_exit=0
  npx prettier --check .                 -> All matched files use Prettier code style!; prettier_check_exit=0
  npm run build                          -> Next.js 16.5.3 (Turbopack) Compiled in 2.9s; TypeScript 3.0s; build_exit=0
  Test-Path .next\standalone             -> standalone_exists=True

Root Isolation, Lockfile & .gitignore (inside g:\programming\provena):
  Test-Path .venv                        -> root_venv_exists=False
  Test-Path backend\.venv                -> backend_venv_exists=True
  Test-Path frontend\package-lock.json   -> frontend_lock_exists=True
  Test-Path frontend\.git                -> frontend_git_exists=False
  git check-ignore -q .impeccable/config.local.json -> local_cfg_ignored=0 (ignored)
  git check-ignore -q .impeccable/config.json       -> shared_cfg_ignored=1 (trackable)
  git check-ignore -q .impeccable/PRODUCT.md        -> product_md_ignored=1 (trackable)
  git check-ignore -q .impeccable/DESIGN.md         -> design_md_ignored=1 (trackable)
  git check-ignore -q .env                          -> dotenv_ignored=0 (ignored)
  git check-ignore -q .env.docker.example           -> dotenv_example_ignored=1 (trackable)
```
*(Minor non-blocking note: `python -c` emitted a `DeprecationWarning` on reading `jsonschema.__version__`, recommending `importlib.metadata` for future runtime version queries; `frontend/` `npm install -D` reported `0 vulnerabilities` alongside upstream `eslint-plugin-*` peer warnings against `eslint@10.17.0` inherited from `create-next-app@16.5.3`.)*

### Atomic Local Commits
- **Commit 1:** `dfc9ba3` — `chore(repo): add root .gitignore preserving .impeccable metadata`
- **Commit 2:** `cacfee8` — `chore(backend): scaffold uv project, Python 3.12 pin, and quality gates`
- **Commit 3:** `549faa2` — `chore(frontend): scaffold Next.js 16 standalone config, npm lockfile, and QA tooling`
- **Commit 4:** `progress.md` itself lands in Commit 4 with message `docs(progress): log P01 completion` (SHA visible in `git log`; intentionally not self-referenced here).

### Handoff Notes for `Prompt 02` (`P02`)
1. **Verify Target Neon `pgvector` `extversion`:** Query `SELECT extversion FROM pg_extension WHERE extname = 'vector';` (checking `0.8.x` vs `1.0.0`) before locking `pgvector/pgvector:<neon-matched-tag>-pg17` in `docker-compose.yml`.
2. **Ensure Docker Desktop Is Running:** Verify `docker info` exits `0` before running `docker compose build` / `up`.
3. **Preserve `backend/Dockerfile` & `frontend/Dockerfile` Constraints:**
   - `backend/Dockerfile`: slim Python 3.12, `uv sync --no-dev --frozen` (or equivalent lockfile install), `fonts-noto-bengali` + minimal Pango/HarfBuzz/Cairo libs for `weasyprint==70.0`, non-root user, writable `/data/storage`, locked `uvicorn provena.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1`, zero GPU/CUDA/PyTorch wheels.
   - `frontend/Dockerfile`: multi-stage standalone Next.js build (`frontend/.next/standalone` already verified; `frontend/public/.gitkeep` already tracked for `COPY public`).
4. **Env Templates:** Create `.env.docker.example` and `.env.cloud.example` matching `implementation.md §4.2` — root `.gitignore` already allows `!.env.*.example`.

---

## Prompt 02 — P02 Dual-Env Docker Compose & Env Templates

- **Status:** `DONE`
- **Date:** `2026-12-22` (`+06:00`)
- **Layer:** `[FOUNDATION]`
- **Summary:** Built reproducible multi-stage Docker images for `backend/` (`python:3.12-slim-bookworm` + `uv:0.14.0` + WeasyPrint 70.0 + `fonts-noto-core` + `fonts-dejavu-core` + single-worker `uvicorn`) and `frontend/` (`node:24.24-slim` standalone Next.js 16), Compose orchestration (`pgvector/pgvector:0.8.7-pg17`, optional `redis` profile, loopback-only ports, least-privilege `frontend` env), `docker-compose.memtest.yml` (512 MB / 512 MB swap / 0.25 CPU), and complete `.env.docker.example` & `.env.cloud.example` templates matching 100% of `implementation.md §4.2` (80 spec variables + 4 Compose Postgres init helpers). Zero application routes, models, migrations, UI pages, or real `.env*` files were created.

### Exact Files Created / Modified
- **Backend Image (`da774bf`):**
  - `backend/Dockerfile` (`python:3.12-slim-bookworm`, `ghcr.io/astral-sh/uv:0.14.0`, `--frozen --no-dev --no-editable`, zero GPU/CUDA/PyTorch wheels, no `uv`/`pytest`/`ruff`/`mypy` in runtime stage, `ca-certificates` + `fontconfig` + `fonts-dejavu-core` + `fonts-noto-core` + Pango/HarfBuzz/Cairo/`libgdk-pixbuf2.0-0`/`shared-mime-info`, non-root `provena` UID `10001`, writable `/data/storage`, root-owned read-only `/app`, `HOME=/tmp`, `XDG_CACHE_HOME=/tmp/.cache`, `COPY pyproject.toml alembic.ini* ./`, `src/`, `config/`, `alembic/`, `seed/`, `.venv/bin` on `PATH`, `CMD ["sh", "-c", "exec uvicorn provena.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]`)
  - `backend/.dockerignore`
- **Frontend Image (`cabce03`):**
  - `frontend/Dockerfile` (`node:24.24-slim` 3-stage `deps`→`builder`→`runner`, `npm ci`, build-time `NEXT_PUBLIC_*` `ARG`s, copies `public/`, `.next/standalone`, `.next/static`, writable `.next/cache`, non-root `nextjs` UID `10001`, `CMD ["node", "server.js"]`)
  - `frontend/.dockerignore`
- **Compose Stack & Memtest (`49260e7`):**
  - `docker-compose.yml` (`name: provena`, no deprecated `version:` key, pinned `pgvector/pgvector:0.8.7-pg17`, fail-closed `${POSTGRES_*}` required interpolation, loopback `127.0.0.1` bindings for `5432`/`8000`/`3000`/`6379`, `backend` `env_file: [{ path: .env.docker, required: false }]` + `WEB_CONCURRENCY: "1"` + `backend_storage:/data/storage` + commented `P06` `/api/v1/health` probe, **least-privilege `frontend.environment` with ONLY the 6 `NEXT_PUBLIC_*` vars — no `env_file`**, optional `redis:7-alpine` strictly under `profiles: ["redis"]` with `--maxmemory 64mb`)
  - `docker-compose.memtest.yml` (`mem_limit: 512m`, `memswap_limit: 512m`, `cpus: 0.25`, `WEB_CONCURRENCY: "1"`, `MAX_CONCURRENT_INGEST_JOBS: "1"`)
- **Env Templates (`4ea3c53`):**
  - `.env.docker.example` (80 spec vars + `POSTGRES_USER`/`POSTGRES_PASSWORD`/`POSTGRES_DB`/`POSTGRES_PORT`; `cookie` + `direct_backend` + `local` + `direct` + `disable` + `TURNSTILE_MODE=off` + `WEB_CONCURRENCY=1`; Python `secrets` commands — zero `openssl`)
  - `.env.cloud.example` (80 spec vars; `bearer` + `presigned_s3` + `s3` + `path` + `pgbouncer` + `require` + `COOKIE_SECURE=true` + `ALLOW_PRIVATE_CUSTOM_ENDPOINTS=false` + `ALLOW_HTTP_CUSTOM_ENDPOINTS=false` + `TURNSTILE_MODE=optional` + `TRUSTED_PROXY_COUNT=1` + Render 512 MB Argon2id tuning + `WEB_CONCURRENCY=1`; zero backend secrets for Vercel)
- **Progress Log (Commit 5):**
  - `progress.md` (updated tracker + checklist + appended this section)

### Key Engineering Decisions & Refinements Applied
1. **Debian `fonts-noto-core` (Not Standalone `fonts-noto-bengali`):** Debian Bookworm/Trixie do not publish a standalone `fonts-noto-bengali` apt package; `Noto Sans Bengali` & `Noto Serif Bengali` ship in `fonts-noto-core` (12.2 MB download / ~42 MB installed). Paired explicitly with `fonts-dejavu-core` (~3 MB) for deterministic Latin sans/mono glyphs (`DejaVu Sans`, `DejaVu Sans Mono`, `DejaVu Serif`) without relying on `fontconfig-config`'s implicit `OR` dependency.
2. **Least-Privilege `frontend.environment`:** Dropped `env_file: .env.docker` from `frontend` (tightening `Prompt 02` literal wording per `sharp-edges`) so `DATABASE_URL`, `BYOK_KEK_KEYS`, `ASSET_URL_SIGNING_KEY`, `S3_SECRET_ACCESS_KEY`, `TURNSTILE_SECRET_KEY`, and `SYSTEM_*_API_KEY` never enter the Next.js Node runtime `process.env`. Only the 6 `NEXT_PUBLIC_*` vars are passed.
3. **`alembic.ini*` Forward-Compatibility:** Because `backend/alembic.ini` lands in `P05`, `COPY pyproject.toml alembic.ini* ./` guarantees BuildKit succeeds cleanly today and automatically copies `alembic.ini` once `P05` adds it.
4. **Placeholder Volume Cleanup (`down -v`):** Step 5 verification used `docker compose --env-file .env.docker.example down -v` so `provena_postgres_data` was NOT left initialized with `CHANGE_ME_LOCAL_ONLY_MIN_16_CHARS`. Normal developer workflows using real `.env.docker` should continue using plain `down` (no `-v`).
5. **Pinned `pgvector` vs Live Neon (`P33` Reminder):**
   - Pinned image: **`pgvector/pgvector:0.8.7-pg17`** (`PostgreSQL 17.12` on Debian 12).
   - Observed extensions (both `pg_available_extensions.name` and installed `pg_extension.extname`): **`vector 0.8.7`**, **`pg_trgm 1.6`**, **`citext 1.6`** — exact match to Neon's documented PG17 matrix (`neon.com/docs/extensions/pg-extensions`).
   - **Mandatory `P33` check:** No `provena` project exists yet in Neon (`aws-ap-southeast-1`; existing unrelated projects were not woken). Neon defaults new projects to **Postgres 18** — explicitly select **Postgres 17** when creating the `provena` project and re-verify `SELECT extversion FROM pg_extension WHERE extname = 'vector';` live in `P33`.

### Verification Commands & Pass Outputs (Captured Live)
```text
Docker Engine & Compose Config:
  docker info | Select-String 'Server Version'           -> Server Version: 29.10.2
  compose config --quiet                                 -> compose=0
  compose + memtest config --quiet                       -> memtest=0
  default services                                       -> backend, frontend, postgres (no redis)
  --profile redis services                               -> backend, frontend, postgres, redis
  frontend.environment keys                              -> EXACTLY the 6 NEXT_PUBLIC_* vars
  config without --env-file                              -> fail-closed exit 1 (missing POSTGRES_USER/PASSWORD/DB)
  memtest rendered backend                               -> mem_limit=536870912 (512m), memswap_limit=536870912, cpus=0.25
  Compose env_file BYOK_KEK_KEYS JSON test               -> {"v1":"CHANGE_ME_BASE64_32_BYTES_FROM_PYTHON_SECRETS"} (intact)

Image Builds & Sizes:
  docker compose --env-file .env.docker.example build backend frontend -> exit 0
  provena-backend:latest  -> 714MB
  provena-frontend:latest -> 380MB
  pgvector/pgvector:0.8.7-pg17 -> 653MB

Backend Container Verification:
  fc-list :lang=bn:
    /usr/share/fonts/truetype/noto/NotoSansBengali-Bold.ttf: Noto Sans Bengali:style=Bold
    /usr/share/fonts/truetype/noto/NotoSansBengali-Regular.ttf: Noto Sans Bengali:style=Regular
    /usr/share/fonts/truetype/noto/NotoSerifBengali-Bold.ttf: Noto Serif Bengali:style=Bold
    /usr/share/fonts/truetype/noto/NotoSerifBengali-Regular.ttf: Noto Serif Bengali:style=Regular
  DejaVu/Noto families -> DejaVu Sans, DejaVu Sans Mono, DejaVu Serif, Noto Sans Bengali, Noto Serif Bengali
  id / python          -> uid=10001(provena) gid=10001(provena) | /app/.venv/bin/python
  /app contents        -> .venv, alembic, config, pyproject.toml, seed, src (app_readonly=ok)
  /data/storage        -> owned by provena:provena (storage_writable=ok)
  dev tools check      -> no_dev_tools=ok (uv/pytest/ruff/mypy absent)
  runtime + WeasyPrint -> imports_ok weasyprint=70.0 pdf_bytes=6845 total_pkgs=73 forbidden_pkgs=0
                          (rendered mixed 'বাংলাদেশ ব্যাংক' + monospace 'BRPD-14' PDF in memory)

Frontend Container Verification:
  id / contents        -> uid=10001(nextjs) gid=10001(nodejs) | /app: .next, node_modules, package.json, public, server.js
  /app/.next/static    -> populated (build id + chunks + media)
  /app/public          -> .gitkeep present
  /app/.next/cache     -> cache_writable=ok

Postgres Startup, Extensions & Cleanup (host port 5432 occupied by wslrelay/com.docker.backend; tested on POSTGRES_PORT=55432):
  up -d --wait postgres -> Healthy (up_exit=0)
  SELECT version()      -> PostgreSQL 17.12 (Debian 17.12-1.pgdg12+1)
  pg_available_extensions (column `name`, not `extname`) -> citext 1.6 | pg_trgm 1.6 | vector 0.8.7 (avail_exit=0)
  CREATE EXTENSION + pg_extension -> citext 1.6 | pg_trgm 1.6 | vector 0.8.7 (ext_exit=0)
  down -v               -> down_v_exit=0; remaining provena volumes = (none); stray containers = (none)

Env Template Parity & Hygiene:
  §4.2 audit script     -> env_parity_ok spec_count=80 docker_count=84 cloud_count=80 (audit_exit=0; zero BOM, zero '$', zero openssl cmds)
  root .env* files      -> ONLY .env.cloud.example and .env.docker.example
  Test-Path .venv       -> False (strict backend/.venv isolation preserved)
```
*(Minor notes: `frontend` `npm ci` printed the same upstream `eslint@10` peer warnings inherited from `create-next-app@16.5.3` noted in `P01`, exiting `0`; the prompt's `pg_available_extensions` snippet referenced column `extname` instead of `name`, so the corrected `WHERE name IN (...)` query was executed and verified alongside `CREATE EXTENSION` + `pg_extension`.)*

### Atomic Local Commits
- **Commit 1:** `da774bf` — `chore(docker): add slim backend Dockerfile with Bengali fonts and single-worker uvicorn`
- **Commit 2:** `cabce03` — `chore(docker): add standalone frontend Dockerfile`
- **Commit 3:** `49260e7` — `chore(docker): add compose stack, redis profile, and 512m memtest override`
- **Commit 4:** `4ea3c53` — `chore(env): add complete Docker and Cloud env example templates`
- **Commit 5:** `progress.md` itself lands in Commit 5 with message `docs(progress): log P02 completion` (SHA visible in `git log`; intentionally not self-referenced here).

### Handoff Notes for `Prompt 03` (`P03`)
1. **Contract Deliverables Only (`[FOUNDATION]`):** Author `contracts/sse-events.schema.json` (JSON Schema Draft 2020-12 covering all Chat & Ingestion SSE events in `implementation.md §4.3`), `docs/master-api-contract.md`, and the `contracts/openapi.snapshot.json` generation convention (actual snapshot frozen in `P19`). Do NOT write routes, models, or UI code.
2. **Host Port `5432` Notice (for `P05`/`P30`):** Port `5432` on this host is currently bound by another Docker container (`wslrelay` / `com.docker.backend`). Do not kill it — set `POSTGRES_PORT=55432` (or `5433`) inside local untracked `.env.docker` (and matching host port in local `DATABASE_URL` when running Alembic from host) if `5432` remains occupied.
3. **`alembic.ini` Auto-Copy (`P05`):** Once `P05` creates `backend/alembic.ini`, `backend/Dockerfile` (`COPY pyproject.toml alembic.ini* ./`) will include it automatically on rebuild; verify `alembic upgrade head` inside the container during `P05`/`P30`.
4. **Healthcheck Activation (`P06`):** Uncomment the DB-free `/api/v1/health` healthcheck in `docker-compose.yml` once `backend/src/provena/main.py` and `api/v1/health.py` land in `P06`.
5. **Cloud Parity Reminder (`P33`):** Select **Postgres 17** when creating the `provena` Neon project and confirm `pgvector` `extversion` matches `0.8.7`.

---

## Prompt 03 — P03 Master API Contract & SSE Schemas

- **Status:** `DONE`
- **Date:** `2026-12-22` (`+06:00`)
- **Layer:** `[FOUNDATION]`
- **Summary:** Froze the shared REST and SSE contract boundary (`contracts/sse-events.schema.json`, `contracts/openapi.snapshot.json`, `docs/master-api-contract.md`) so Track 1 (`backend/`, `P04`–`P19`) and Track 2 (`frontend/`, `P20`–`P29`) proceed strictly independently with zero contract drift. Verified Draft 2020-12 compliance, 11/11 SSE event schemas (positive + negative checks), 24/24 error codes verbatim, 66/66 REST endpoints, and complete PRD traceability (6 screens, 8 flows, 8 error/edge-case rows). Zero FastAPI routes, ORM models, Python scripts, TypeScript clients, or UI edits were created.

### Exact Files Created / Modified
- **Contracts (`c839372`):**
  - `contracts/sse-events.schema.json` (JSON Schema Draft 2020-12; `oneOf` covering 8 Chat Query SSE events: `meta`, `status`, `trace_step`, `token`, `citation`, `failover_toast`, `done`, `error` + 3 Ingestion Progress SSE events: `doc_status`, `page_progress`, `heartbeat`; `additionalProperties: false` on every envelope and payload; shared `$defs` enums aligned 1:1 to `implementation.md §4.1` and `§4.3`, including all 24 verbatim `error_code` values and `failover_reason_code`)
  - `contracts/openapi.snapshot.json` (valid minimal OpenAPI `3.1.0` placeholder marked `version: "0.0.0-placeholder"` and `"x-provena-snapshot-status": "placeholder"`; deterministically overwritten by `backend/scripts/export_openapi.py` in `P19` and consumed by `openapi-typescript` in `P21`)
- **Master Contract Specification (`081bf53`):**
  - `docs/master-api-contract.md` (base wire conventions, `openapi.snapshot.json` regeneration workflow, 6 auth scopes, dual `cookie` vs `bearer` transport & CSRF rules, pagination envelope, `ErrorEnvelope` + all 24 verbatim machine error codes, dual `direct_backend` vs `presigned_s3` upload protocol with SigV4-signed `Content-Type`/`Content-Disposition` PUT headers, JSON URL-minting with zero `302` redirects + inlined `assets[]`/`page_render` + `local` HMAC payload contract + `provena-asset:<asset_id>` `rehype-sanitize` rules, all 66 REST endpoints across 9 domains, `fetch` + `ReadableStream` SSE rules, PRD traceability tables for Screens 1–6 / Flows 1–8 / Edge Cases 1–8 + Version Conflict + `pending_vision_limit`, and §7 non-goals & guardrails)
- **Progress Log (Commit 3):**
  - `progress.md` (updated `Prompt 03` tracker row + appended this section)

### Frozen Wire-Level Decisions & Refinements Applied
1. **Wakeup Auth Header (`POST /api/v1/internal/wakeup`):** `X-Internal-Wakeup-Token` checked via `hmac.compare_digest` against `INTERNAL_WAKEUP_TOKEN` (`503` when env var unset, `403 FORBIDDEN` when header missing/invalid) — avoids colliding with session `Authorization: Bearer` semantics.
2. **`PROVIDER_AUTH_FAILED` ≠ `401`:** Mapped to HTTP **`502`** (never `401`) so frontend `client.ts` never misinterprets a bad BYOK key as an expired Provena user session and wipes `localStorage`. `POST /api/v1/providers/{provider_id}/test` returns `200 { ok: false, latency_ms, error_code, error_message }` for live probe failures.
3. **Zero-Extra-Dependency Format Patterns (`sse-events.schema.json`):** Added explicit RFC 3339 / ISO-8601 UTC `pattern` on `utc_datetime` (`heartbeat.ts`) and canonical UUID `pattern` on `uuid` alongside `format` keywords, so Python `jsonschema` strictly rejects invalid timestamps/UUIDs without requiring optional `rfc3339-validator` extras.
4. **Pre-Triage Safety (`page_progress.extraction_mode`):** Nullable (`digital` | `vision` | `skipped_blank` | `text_direct` | `null`) so early `queued` / pre-triage `failed` page progress events never violate the schema.
5. **Aligned Enums & Pagination:** `failover_toast.reason_code` locked to 10 canonical lowercase snake_case codes (`rate_limited`, `quota_exhausted`, `timeout`, `provider_5xx`, `connection_error`, `provider_auth_failed`, `invalid_response`, `token_budget_exceeded`, `cooldown_skip`, `model_unavailable`); `trace_step.status` locked to `["running", "ok", "skipped", "warning", "error"]`; `trace_step.summary` as a structured object (supporting `sub_queries[]`, `note`, `rewrite_query`, `input`, `output`); `done.provider_id`/`model_id`/`estimated_cost_usd` nullable; list pagination envelope `{ items, total, page, page_size, has_more }` (`page=1`, `page_size=20`, max `100`); preflight returns `200` (`duplicate_skip`/`version_conflict`) while upload/commit-upload returns `409` (`DUPLICATE_SKIPPED`/`VERSION_CONFLICT`).

### Verification Commands & Pass Outputs (Captured Live Inside `backend/.venv`)
```text
uv run python -c "... Draft202012Validator.check_schema(s) ..."
  -> SSE schema valid Draft 2020-12

Inline validation + spec-compliance sweep (uv run python -):
  -> hygiene_ok=3/3 (UTF-8 no BOM, LF-only)
  -> openapi_placeholder_ok=3.1.0
  -> sse_events_verified=11/11 (valid + missing-field fail + extra-prop fail + utc pattern + nullable extraction_mode + enum/uuid checks)
  -> error_codes_verified=24/24 (verbatim in schema + contract)
  -> rest_routes_verified=66/66 (including all 8 spotlight routes: /internal/wakeup, /original-url, /assets/{asset_id}/url, /original, /assets/{asset_id}, /continue-vision, /retry-failed-pages, /load-sample)
  -> prd_traceability_verified=screens:6/6 flows:8/8 edge_cases:8/8
  -> root_venv_exists=False
```
*(No browser automation or screenshot tools invoked; zero `git push` executed; protected baseline files and `backend/src/*`, `backend/config/*`, `frontend/*` untouched.)*

### Atomic Local Commits
- **Commit 1:** `c839372` — `chore(contracts): add Draft 2020-12 SSE events JSON schema and OpenAPI placeholder`
- **Commit 2:** `081bf53` — `docs(contracts): freeze master REST/SSE API contract and PRD mapping`
- **Commit 3:** `progress.md` itself lands in Commit 3 with message `docs(progress): log P03 completion` (SHA visible in `git log`; intentionally not self-referenced here).

### Handoff Notes for `Prompt 04` (`P04`)
1. **Track 1 Begins (`[BACKEND]` — 100% Python, Zero Frontend):** Do **not** touch `frontend/` or load UI skills. Run all `uv`, `pytest`, `ruff`, and `mypy` commands strictly inside `g:\programming\provena\backend` (`backend/.venv`; keep root `.venv` absent). Use `mypy` (`strict = true`), not `ty`, and Python `hypothesis` under `backend/tests/unit/`.
2. **Externalized Catalog & Gates:** Populate `backend/config/provider_catalog.json` and `backend/config/pricing_catalog.json` from `implementation.md §2.4` December 2026 candidate snapshot with required `verification_status` + `verified_at` fields, capability flags, privacy flags, and MRL truncation configs mapping into `SUPPORTED_INDEXED_EMBEDDING_DIMS` (`[768, 1024, 1536]`, all `<= 4000` `halfvec` HNSW cap). **Never** include `gemini-2.5-*` or retired Groq Llama models in default catalogs.
3. **Offline Gate + Live CLI (`backend/scripts/verify_catalog.py`):** Enforce schema compliance, banned-slug check, required `verification_status`/`verified_at`, and embedding-dim/MRL check offline in `pytest`; keep live `/models` check warning-only for keyless providers in `P04` (mandatory `--strict` gate in `P12`, `P18`, `P33`).
4. **Error Envelope Parity (`core/errors.py`):** Align typed exceptions 1:1 with `docs/master-api-contract.md §4.2` — all **24** verbatim machine codes, `Retry-After` HTTP header mirroring, sanitized `INTERNAL_ERROR` copy, and **`PROVIDER_AUTH_FAILED` mapped to HTTP `502`** (never `401`).
5. **Fail-Closed Core Modules:** Reject `WEB_CONCURRENCY > 1` when `JOB_RUNNER_MODE=inprocess_db`, missing `ASSET_URL_SIGNING_KEY` when `STORAGE_BACKEND=local`, bad/short `BYOK_KEK_KEYS`, missing active KEK version, and invalid `SUPPORTED_INDEXED_EMBEDDING_DIMS`; warn on `DB_SSL_MODE=disable` in `production`; pin DNS IP & unwrap `::ffff:*` IPv4-mapped IPv6 + block redirects in `core/http_client.py`; preserve `BRPD-14`/`ERR_409_IDEMPOTENCY` and Bengali `\p{L}|\p{N}` in `core/normalization.py` and `core/text_validation.py`.

---

## Prompt 04 — P04 Core Config, Redacted Logging, Errors, SSRF HTTP & Catalog Gate

- **Status:** `DONE`
- **Date:** `2026-12-22` (`+06:00`)
- **Layer:** `[BACKEND]`
- **Summary:** Implemented Track 1's foundational Python core modules under `backend/src/provena/core/`, populated the externalized December 2026 candidate provider and pricing catalogs (`backend/config/`), added the offline catalog gate and live `/models` verification CLI (`backend/scripts/verify_catalog.py`), and verified all invariants with TDD unit and `hypothesis` property-based tests (116 passed, zero `ruff`/`mypy` issues). Zero ORM models, Alembic migrations, FastAPI routes, storage adapters, auth services, `core/security.py`, or `frontend/` files were touched.

### Exact Files Created / Modified
- **Config, Catalogs, CLI & Dev Type Stubs (`42d3db2`):**
  - `backend/src/provena/core/__init__.py` (0-byte empty package marker)
  - `backend/src/provena/core/config.py` (`Settings` covering all 74 backend env vars from `implementation.md §4.2`, Draft 2020-12 JSON Schemas `PROVIDER_CATALOG_SCHEMA` & `PRICING_CATALOG_SCHEMA`, Pydantic catalog models, `validate_catalog_offline`, `load_provider_catalog`, `load_pricing_catalog`, `resolve_backend_path`, `load_settings`)
  - `backend/config/provider_catalog.json` (replaced `P01` empty scaffold: 9 providers, 20 grounded December 2026 candidate models, 5 isolated embedding profiles, `default_routing`, `default_fallbacks`; zero banned slugs)
  - `backend/config/pricing_catalog.json` (replaced `P01` empty scaffold: 20 `model_rates` + 6 `vision_page_rates`, all free-tier `0.0` USD)
  - `backend/scripts/verify_catalog.py` (offline gate + live `/models` probe reading env directly with zero `.env`/`BYOK_KEK_KEYS` dependency, `--strict` flag, secret-redacted output)
  - `backend/pyproject.toml`, `backend/uv.lock` (added dev-group `types-jsonschema==4.26.0.20261220` and `types-regex==2026.12.19.20261222` so `mypy --strict` verifies both without `ignore` comments)
- **Redacted Logging & Error Envelope (`de91365`):**
  - `backend/src/provena/core/logging.py` (`structlog` JSON processor attaching `request_id`/`workspace_id`/`job_id`/`provider_id`, ref-counted dynamic secret registry, `register_env_secrets` binary-KEK-safe base64 + hex registration with zero UTF-8 decode of raw AES bytes, `redact_text`, cycle/depth-safe recursive `redact_value`, `format_exc_info` executed **before** redaction)
  - `backend/src/provena/core/errors.py` (`ErrorCode` StrEnum with all 24 verbatim machine codes matching `contracts/sse-events.schema.json`, `ERROR_HTTP_STATUS` with `PROVIDER_AUTH_FAILED -> 502` guarded against `401` override, `ErrorEnvelope`, `ProvenaError` + 24 typed subclasses incl. non-shadowing `ProvenaValidationError`, secret-scrubbed `serialize_error`, `error_response_from_exception`, `register_exception_handlers`)
- **SSRF-Safe DNS-Pinned HTTP Transport (`72f9cd4`):**
  - `backend/src/provena/core/http_client.py` (`validate_ip_address` unwrapping IPv4-mapped `::ffff:*`, deprecated `::/96`, 6to4, teredo, and NAT64 prefixes; `validate_outbound_url` enforcing HTTPS when `ALLOW_HTTP_CUSTOM_ENDPOINTS=false`, no userinfo/control chars, valid port; `resolve_and_validate_host` resolving once and failing closed on empty or mixed public/private DNS; `SSRFGuardedNetworkBackend` pinning DNS once, iterating validated IPs on TCP connect failure without re-resolving, and failing closed on `connect_unix_socket`; `SSRFGuardedTransport` preserving `Host`/SNI and blocking `301`/`302`/`303`/`307`/`308` redirects; `create_ssrf_safe_client` with `follow_redirects=False` and `trust_env=False`)
- **Unicode Normalization & Prompt Validation (`2aa2d1d`):**
  - `backend/src/provena/core/normalization.py` (`to_nfc`, `fold_bengali_numerals`, `normalize_text` preserving ZWJ/ZWNJ + codes, mathematically idempotent dual-token `normalize_for_search`, `extract_code_tokens`)
  - `backend/src/provena/core/text_validation.py` (`regex` `[\p{L}\p{N}]` `has_meaningful_content`, `validate_prompt_text` with NFC + `max_chars` guard and contract UX copy)
- **TDD Unit & Property-Based Tests (`54790b3`):**
  - `backend/tests/__init__.py`, `backend/tests/unit/__init__.py`
  - `backend/tests/unit/test_config.py`, `test_catalog.py`, `test_logging.py`, `test_errors.py`, `test_http_client.py`, `test_normalization.py`, `test_text_validation.py`
- **Progress Log (Commit 6):**
  - `progress.md` (updated `Prompt 04` tracker row + appended this section)

### Catalog Schema Fields, Grounded Entries & Verification Warnings
- **Providers (9):** `gemini`, `openrouter`, `groq`, `openai`, `anthropic`, `custom_openai`, `cloudflare_workers_ai`, `jina`, `cohere` — each carries `id`, `display_name`, `adapter_kind`, `base_url` (`null` for `custom_openai`), `models_path`, `auth_header_mode` (Gemini uses `x-goog-api-key` header, never `?key=` URL param), `auth_env_var`, optional `account_id_env_var`, `supports_byok`, `supports_system_key`, `supports_data_collection_deny`, `requires_custom_base_url`, `privacy_tier`, `privacy_notice`. Zero ungrounded OpenAI/Anthropic/Jina/Cohere model slugs invented.
- **Models (20 grounded from `implementation.md §2.4`):** Every entry requires `verification_status` (`public_listed | account_verified | candidate_unverified`), `verified_at` key (ISO-8601 date required when status != `candidate_unverified`; `null` + `verification_note` for auth-gated/unchecked candidates), `model_kind`, `enabled`, `is_free_tier`, `supports_vision`, `supports_tools`, `supports_structured_output`, `supports_thought_signature`, `thinking_param_mode`, `max_request_tokens`, `tpm_limit`, `privacy_tier`, `privacy_notice`.
  - **5 Gemini (`candidate_unverified`, `verified_at: null`):** `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-3.8-flash` (reserved ~20 RPD fallback), `gemini-embedding-001`, `gemini-embedding-2`.
  - **11 OpenRouter `:free` (`public_listed`, `verified_at: "2026-12-21"`):** all 9 chat/VL + 2 embed slugs listed in `§2.4`.
  - **3 Groq (`public_listed`, `verified_at: "2026-12-21"`):** `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b` (`is_preview: true`, max 3 imgs/req, 2048 tok/img, 8K TPM cap).
  - **1 Cloudflare Workers AI (`candidate_unverified`, `verified_at: null`):** `@cf/baai/bge-m3`.
- **Embedding Profiles (5 isolated `space_key`s, all mapped into `[768, 1024, 1536]`):** `@cf/baai/bge-m3` (`1024` native, default), `gemini-embedding-001` (`3072 -> 1536`, `l2_manual`), `gemini-embedding-2` (`3072 -> 1536`, `native`), `nvidia/nemotron-3.5-embed-8b:free` (`4096 -> 1536`, `l2_manual`), `nvidia/nemotron-3.5-embed-1b:free` (`2048 -> 1024`, `l2_manual`).
- **Default Routing & Fallbacks:** OpenRouter `:free` sits **ahead of** Groq 8K TPM for `llm` synthesis; `eval_judge` defaults to `openrouter/prime-intellect/intellect-4:free`; `reranker` defaults to `null` (RRF-only fallback).
- **`verify_catalog.py` Exit Semantics & P04 Warnings:** Offline gate failure always exits `1`; any configured provider key that fails live verification reports `FAIL` and exits `1`; keyless providers emit `WARN` and exit `0` without `--strict` (exit `1` with `--strict` for enabled `default_routing` providers). Live run in `P04` emitted `WARN` for all 6 system-key providers (`gemini`, `openrouter`, `groq`, `cloudflare_workers_ai`, `jina`, `cohere`) — re-run with `--strict` and real keys before `P12`, `P18`, and `P33`.

### Locked Environment Validation Rules (`core/config.py`)
- Exact **74 backend env var** parity verified against both `.env.docker.example` and `.env.cloud.example` (`extra="ignore"`, `env_file=None`, `hide_input_in_errors=True`, secret fields wrapped in `SecretStr` so `ValidationError` never echoes raw secrets).
- `BYOK_KEK_KEYS`: non-empty JSON object mapping non-empty version labels to strict base64 strings decoding to **exact 32 bytes**; `BYOK_ACTIVE_KEK_VERSION` must exist in keyring; `BYOK_FINGERPRINT_KEY >= 32` UTF-8 bytes.
- `STORAGE_BACKEND=local` requires `ASSET_URL_SIGNING_KEY >= 32` UTF-8 bytes and `LOCAL_STORAGE_PATH`; `STORAGE_BACKEND=s3` requires `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_REGION`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`; `UPLOAD_STRATEGY=presigned_s3` requires `STORAGE_BACKEND=s3` (all other 3 `AUTH_TRANSPORT`/`UPLOAD_STRATEGY` combos permitted for `P30` and custom-domain deployments).
- `JOB_RUNNER_MODE=inprocess_db` rejects `WEB_CONCURRENCY > 1` and `MAX_CONCURRENT_INGEST_JOBS > 1`; `JOB_HEARTBEAT_SECONDS < JOB_LEASE_SECONDS`.
- `ARGON2_MEMORY_COST_KIB` (`8192..1_048_576` and `>= 8 * ARGON2_PARALLELISM`), `ARGON2_TIME_COST` (`1..20`), `ARGON2_PARALLELISM` (`1..16`).
- `SUPPORTED_INDEXED_EMBEDDING_DIMS`: non-empty JSON list of unique positive ints (no booleans), every dim `<= 4000` (`halfvec` HNSW cap).
- `APP_ENV=production`: rejects `AUTH_TRANSPORT=cookie` with `COOKIE_SECURE=false` and wildcard `PUBLIC_FRONTEND_ORIGIN="*"`; emits `warnings.warn(..., UserWarning)` on `DB_SSL_MODE=disable`.

### Verification Commands & Pass Outputs (Captured Live Inside `backend/.venv`)
```text
TDD Red Phase (pre-implementation):
  uv run pytest tests/unit -m unit -v   -> 7 collection errors (ModuleNotFoundError: No module named 'provena.core'); exit=1

Final Green Verification (post-fix; Hypothesis caught U+2126 OHM SIGN NFC -> U+03A9 Ω in test_normalization.py):
  uv run pytest tests/unit -m unit -q   -> 116 passed in 2.21s; pytest_exit=0
  uv run ruff check src tests scripts   -> All checks passed!; ruff_check_exit=0
  uv run ruff format --check src tests scripts -> 18 files already formatted; ruff_format_exit=0
  uv run mypy src/provena               -> Success: no issues found in 8 source files; mypy_exit=0
  uv run python scripts/verify_catalog.py -> OK: Offline catalog gate passed. + 6 WARN (keyless); verify_catalog_exit=0
  uv run python scripts/verify_catalog.py --strict -> FAIL: --strict requires live verification for all default_routing providers.; verify_catalog_strict_exit=1
  root_venv_exists=False
  hygiene_bad=[] checked=18 (UTF-8 no BOM, LF-only)
  hardcode audit (AST scan of src/provena/**/*.py against all 20 catalog model_ids & 8 non-null base_urls) -> 0 hits
```
*(Minor pre-existing note from `P01`'s `pyproject.toml`: `pytest-asyncio` emits `PytestDeprecationWarning: asyncio_default_fixture_loop_scope is unset`; zero test errors or failures. Zero browser automation invoked; zero `git push` executed; `frontend/` untouched.)*

### Atomic Local Commits
- **Commit 1:** `42d3db2` — `feat(backend): add fail-fast config, December 2026 catalogs, and verify_catalog CLI`
- **Commit 2:** `de91365` — `feat(backend): add secret-redacted structlog logging and 24-code error envelope`
- **Commit 3:** `72f9cd4` — `feat(backend): add DNS-pinned SSRF-safe async httpx transport`
- **Commit 4:** `2aa2d1d` — `feat(backend): add Unicode/Bengali normalization and prompt validation`
- **Commit 5:** `54790b3` — `test(backend): add P04 unit and hypothesis property-based test suites`
- **Commit 6:** `progress.md` itself lands in Commit 6 with message `docs(progress): log P04 completion` (SHA visible in `git log`; intentionally not self-referenced here).

### Handoff Notes for `Prompt 05` (`P05`)
1. **Docker Postgres Required:** Start `postgres` (`pgvector/pgvector:0.8.7-pg17`) before running Alembic `upgrade head` → `downgrade base` → `upgrade head` and `EXPLAIN` tests. Recall from `P02` that host port `5432` was occupied by another container (`wslrelay`/`com.docker.backend`) — use `POSTGRES_PORT=55432` (or `5433`) in local untracked `.env.docker` if `5432` is still bound.
2. **Tiny-Table `Seq Scan` `EXPLAIN` Gotcha:** On tiny seeded tables, PostgreSQL's planner prefers `Seq Scan` over partial expression HNSW indexes even when the index predicate matches! In `P05` integration tests verifying HNSW index usage across `{768, 1024, 1536}`, either seed enough rows per dim or run `SET LOCAL enable_seqscan = off;` **inside the `EXPLAIN` test transaction only** alongside the shared query helper's literal `WHERE embedding_dim = D`, `LIMIT`, and bare `ORDER BY embedding::halfvec(D) <=> $1::halfvec(D)`.
3. **Neon `-pooler` & Schema Invariants:** Strip `sslmode` and `channel_binding` in `db/dsn.py` (passing `ssl.SSLContext` when `DB_SSL_MODE=require`); configure `NullPool` + `statement_cache_size=0` + `prepared_statement_cache_size=0` + UUID `prepared_statement_name_func` when `DB_POOL_MODE=pgbouncer`; run `alembic/env.py` strictly against `DATABASE_URL_DIRECT`. On `chunk_embeddings`, omit `created_at` (preserves 5 tuples/page for `768`-dim), enforce composite FK `(embedding_profile_id, embedding_dim) -> embedding_profiles(id, dimensions)`, `CHECK (vector_dims(embedding) = embedding_dim)`, and partial expression HNSW indexes for `SUPPORTED_INDEXED_EMBEDDING_DIMS`.
4. **`alembic.ini` Auto-Copy:** Once `P05` creates `backend/alembic.ini`, `backend/Dockerfile` (`COPY pyproject.toml alembic.ini* ./`) will include it automatically on rebuild.
5. **Strict Python Isolation:** Continue running all `uv`, `pytest`, `ruff`, `mypy`, and `alembic` commands strictly inside `g:\programming\provena\backend` (`backend/.venv`; keep root `.venv` absent).

---

## Prompt 05 — P05 Dual-URL DB Engine & 26-Table Alembic Schema

- **Status:** `DONE`
- **Date:** `2026-12-22` (`+06:00`)
- **Layer:** `[BACKEND]`
- **Summary:** Implemented the complete Neon-safe async SQLAlchemy 2.1 database layer under `backend/src/provena/db/`, all **26** ORM tables from `implementation.md §4.1` across 7 domain modules, direct-URL `NullPool` Alembic configuration (`alembic.ini`, `alembic/env.py`, `alembic/script.py.mako`), and the reversible initial schema revision (`0001_initial_schema`). Verified `upgrade head` → `downgrade base` → `upgrade head`, `alembic check`, 5-tuples/8 KB page packing at `768` dims, partial expression HNSW index selection across `{768, 1024, 1536}` via `EXPLAIN`, filtered `JOIN document_chunks` KNN queries, top-level transaction-local `SET LOCAL` scoping, `168/168` pytest tests, `ruff check`/`format`, and `mypy --strict`. Zero `ObjectStorage`, auth routes, FastAPI `main.py`, ingestion, retrieval pipelines, `frontend/` files, or real `.env*` files were created.

### Exact Files Created / Modified
- **Engine, Sanitizer & Base (`48044ba`):**
  - `backend/src/provena/db/__init__.py` (0-byte package marker)
  - `backend/src/provena/db/base.py` (deterministic `NAMING_CONVENTION`, `Base`, `sql_in_check`, `hnsw_index_name`, `build_partial_hnsw_index_ddl`)
  - `backend/src/provena/db/dsn.py` (`SanitizedDSN` with password-hiding `__repr__`, `sanitize_dsn` normalizing `postgres://`/`postgresql://` to `postgresql+asyncpg://`, stripping `sslmode` & `channel_binding` case-insensitively, attaching `ssl.create_default_context()` when `DB_SSL_MODE=require`; `get_database_url_direct_from_env`, `get_db_ssl_mode_from_env`, `get_indexed_embedding_dims_from_env`)
  - `backend/src/provena/db/session.py` (`build_engine_kwargs`, `create_db_engine`, `create_db_engine_from_settings`, `create_session_factory` — `NullPool` + `statement_cache_size=0` + `prepared_statement_cache_size=0` + UUID `prepared_statement_name_func` under `pgbouncer`, `AsyncAdaptedQueuePool` + `pool_pre_ping=True` under `direct`; `run_with_iterative_scan` executing `SET LOCAL hnsw.iterative_scan = 'relaxed_order'` & `SET LOCAL hnsw.max_scan_tuples = <N>`; single shared `build_chunk_embedding_knn_sql` / `query_chunk_embeddings` helper requiring validated literal integer `WHERE ce.embedding_dim = D`, optional filtered `JOIN document_chunks`, bare cosine `ORDER BY`, and `LIMIT :limit`)
- **26-Table ORM Models & Ruff Config (`197794a`):**
  - `backend/pyproject.toml` (added `alembic/env.py = ["INP001"]` and `src/provena/db/models/*.py = ["TC003"]` because SQLAlchemy 2.x evaluates `Mapped[...]` annotations at runtime)
  - `backend/src/provena/db/models/__init__.py` (exports `Base` and all 26 model classes)
  - `backend/src/provena/db/models/identity.py` (`users`, `user_sessions`)
  - `backend/src/provena/db/models/workspace.py` (`workspaces`, `embedding_profiles`)
  - `backend/src/provena/db/models/document.py` (`documents`, `document_relations`, `document_pages`, `document_assets`, `document_chunks`, `chunk_embeddings`)
  - `backend/src/provena/db/models/chat.py` (`conversations`, `messages`, `message_citations`, `trace_steps`)
  - `backend/src/provena/db/models/provider.py` (`provider_credentials`, `routing_configs`, `fallback_priorities`, `provider_cooldowns`, `provider_usage_events`)
  - `backend/src/provena/db/models/eval.py` (`eval_datasets`, `eval_cases`, `eval_runs`, `eval_results`)
  - `backend/src/provena/db/models/ops.py` (`background_jobs`, `quota_usage_daily`, `demo_response_cache`)
- **Alembic Setup & Initial Migration (`2eae56d`):**
  - `backend/alembic.ini` (`script_location = %(here)s/alembic`, `prepend_sys_path = %(here)s/src`, blank `sqlalchemy.url`)
  - `backend/alembic/script.py.mako`
  - `backend/alembic/env.py` (strictly reads `DATABASE_URL_DIRECT` via `db/dsn.py` with `NullPool`; zero fallback to `DATABASE_URL`)
  - `backend/alembic/versions/0001_initial_schema.py` (self-contained DDL snapshot enabling `vector`, `pg_trgm`, `citext`, creating all 26 tables, constraints, generated `'simple'` `tsvector`, GIN / `pg_trgm` / partial unique indexes, dynamic partial HNSW indexes from `SUPPORTED_INDEXED_EMBEDDING_DIMS`, and clean reverse-order `downgrade()` leaving extensions intact)
- **TDD Unit & Integration Tests (`5d97348`):**
  - `backend/tests/unit/test_db_dsn.py`, `backend/tests/unit/test_db_session.py`
  - `backend/tests/integration/__init__.py`, `backend/tests/integration/conftest.py`, `backend/tests/integration/test_schema_and_vector_indexes.py`
- **Progress Log (Commit 5):**
  - `progress.md` (updated `Prompt 05` tracker row + appended this section)

### Schema, Packing, Extensions & `EXPLAIN` Evidence
- **Alembic Head Revision ID:** `0001_initial_schema` (`down_revision = None`)
- **Confirmed Tables (`26` total in `public`, excluding `alembic_version`):** `users`, `user_sessions`, `workspaces`, `embedding_profiles`, `documents`, `document_relations`, `document_pages`, `document_assets`, `document_chunks`, `chunk_embeddings`, `conversations`, `messages`, `message_citations`, `trace_steps`, `provider_credentials`, `routing_configs`, `fallback_priorities`, `provider_cooldowns`, `provider_usage_events`, `eval_datasets`, `eval_cases`, `eval_runs`, `eval_results`, `background_jobs`, `quota_usage_daily`, `demo_response_cache`.
- **Confirmed Extensions (`pgvector/pgvector:0.8.7-pg17`):** `citext 1.6`, `pg_trgm 1.6`, `vector 0.8.7`.
- **Approved Schema Refinements Applied:**
  1. Partial unique index `uq_documents_active_workspace_sha256` on `documents (workspace_id, content_sha256) WHERE status NOT IN ('failed', 'cancelled')` so failed/cancelled uploads never block re-upload.
  2. `run_with_iterative_scan` non-leak test executes two top-level transactions on a single `pool_mode="direct"` (`pool_size=1, max_overflow=0`) backend connection so `vector.so` stays loaded and proves `SET LOCAL` reverts on commit (same `pg_backend_pid()`).
  3. `workspaces.embedding_profile_id` kept **nullable** (`UUID NULL REFERENCES embedding_profiles(id) ON DELETE RESTRICT`) so `P06` workspace creation stays decoupled from seeded profiles; filtered `JOIN document_chunks` path (`document_ids`, `tags`, `document_year`) covered by live integration test.
  4. Portable `TEXT + CHECK` enum guards aligned 1:1 with `contracts/sse-events.schema.json` and `implementation.md §4.1`; `num_nonnulls(owner_user_id, owner_session_id) = 1` XOR checks + dual partial unique indexes for nullable owner columns (`provider_credentials`, `routing_configs`, `fallback_priorities`).
- **`chunk_embeddings` Narrow Packing Verified Live:** Exact 5 columns in optimal alignment order `(chunk_id, embedding_profile_id, workspace_id, embedding_dim, embedding)` — **no `created_at` column**, untyped `halfvec`, composite FK `(embedding_profile_id, embedding_dim) -> embedding_profiles(id, dimensions)`, `CHECK (vector_dims(embedding) = embedding_dim)`, `CHECK (embedding_dim > 0 AND embedding_dim <= 4000)`. Measured `pg_column_size(ce.*) = 1620` bytes (`1624` MAXALIGN + `4` lineptr = `1628 B/row`; `5 × 1628 = 8140 ≤ 8168`), empirically packing **5 tuples on one 8 KB page** (`(2,1)..(2,5)`).
- **Partial Expression HNSW Indexes (`SUPPORTED_INDEXED_EMBEDDING_DIMS=[768,1024,1536]`):**
  - `EXPLAIN` verified against the exact SQL emitted by `build_chunk_embedding_knn_sql(...)`.
  - **Test-TX Planner Scoping Note:** `SET LOCAL enable_seqscan = off` **and** `SET LOCAL enable_sort = off` were scoped **strictly inside the `EXPLAIN` test transaction** (production never disables `seqscan` or `sort`) because on empty/60-row tables PostgreSQL estimates `ix_chunk_embeddings_workspace_profile_dim` (btree) + `Sort` cheaper than HNSW (`Startup Cost 4.01, Total Cost 8.03`).
  - `EXPLAIN_768: Index Scan ix_chunk_embeddings_hnsw_768 startup= 4.01 total= 8.03`
  - `EXPLAIN_1024: Index Scan ix_chunk_embeddings_hnsw_1024 startup= 4.01 total= 8.03`
  - `EXPLAIN_1536: Index Scan ix_chunk_embeddings_hnsw_1536 startup= 4.01 total= 8.03`
- **`alembic check` Note:** Returned `No new upgrade operations detected. exit=0` (with 3 expected upstream Alembic info/warning lines noting operator-clause expression indexes `ix_chunk_embeddings_hnsw_{768,1024,1536}` cannot be compared structurally and are skipped).

### Verification Commands & Pass Outputs (Captured Live Inside `backend/.venv`)
```text
Isolated Test Postgres: pgvector/pgvector:0.8.7-pg17 on 127.0.0.1:55432 (left bizpilot-* untouched)

TDD Red Phase (pre-implementation):
  uv run pytest tests/unit/test_db_dsn.py tests/unit/test_db_session.py tests/integration/test_schema_and_vector_indexes.py -v
    -> ModuleNotFoundError: No module named 'provena.db' (exit=1)

Alembic Round-Trip & Drift Check:
  uv run alembic upgrade head    -> Running upgrade  -> 0001_initial_schema (exit=0)
  uv run alembic downgrade base  -> Running downgrade 0001_initial_schema -> (exit=0)
  uv run alembic upgrade head    -> Running upgrade  -> 0001_initial_schema (exit=0)
  uv run alembic current         -> 0001_initial_schema (head) (exit=0)
  uv run alembic check           -> No new upgrade operations detected. (exit=0)

Final Green Verification:
  uv run pytest tests/unit tests/integration -v -> 168 passed in 3.33s (pytest_exit=0)
  uv run ruff check src tests alembic           -> All checks passed! (ruff_check_exit=0)
  uv run ruff format --check src tests alembic  -> 36 files already formatted (ruff_format_exit=0)
  uv run mypy src/provena                       -> Success: no issues found in 20 source files (mypy_exit=0)

Extensions & Table Count Summary:
  EXTS: [('citext', '1.6'), ('pg_trgm', '1.6'), ('vector', '0.8.7')]
  TABLE_COUNT: 26

Teardown & Hygiene:
  docker compose --env-file .env.docker.example down -v -> down_v_exit=0 (zero provena containers/volumes remain)
  root_venv_exists=False
  root .env* files -> ONLY .env.cloud.example and .env.docker.example
  hygiene_bad=[] checked=22 (UTF-8 no BOM, LF-only)
```
*(Initial integration test run caught 3 real test-harness nuances and fixed them cleanly: un-vacuumed dead tuples on page 0 from prior rolled-back TX, `NullPool` backend switch before `SHOW hnsw.iterative_scan`, and `btree+Sort` costing lower than HNSW on 0/60-row tables; plus `mypy` unreachable checks on `Literal` parameters and Ruff `TC003` on SQLAlchemy runtime `Mapped[...]` annotations. Pre-existing `pytest-asyncio` `PytestDeprecationWarning` from `P01` remains unchanged. Zero browser automation invoked; zero `git push` executed; `frontend/` untouched.)*

### Atomic Local Commits
- **Commit 1:** `48044ba` — `feat(db): add Neon-safe DSN sanitizer, dual-mode async engine, and shared halfvec helper`
- **Commit 2:** `197794a` — `feat(db): add full 26-table SQLAlchemy ORM schema across 7 domains`
- **Commit 3:** `2eae56d` — `feat(alembic): configure direct-URL async Alembic and initial 26-table migration`
- **Commit 4:** `5d97348` — `test(db): add P05 unit and Postgres/pgvector integration tests`
- **Commit 5:** `progress.md` itself lands in Commit 5 with message `docs(progress): log P05 completion` (SHA visible in `git log`; intentionally not self-referenced here).

### Handoff Notes for `Prompt 06` (`P06`)
1. **Mandatory `rebind_credential_owner` Hook in `auth/service.py`:** Include a **`rebind_credential_owner` no-op hook** in `auth/service.py` invoked during anonymous-session → registered-user migration/merge so **`P07`** can cleanly plug in BYOK AES-256-GCM AAD re-encryption (`session:<sid>` → `user:<uid>`) without refactoring auth migration flows!
2. **Nullable `workspaces.embedding_profile_id`:** `workspaces.embedding_profile_id` is intentionally nullable so `P06` workspace CRUD/creation works cleanly before `P09` seeds `embedding_profiles`.
3. **Storage & Security Guardrails:**
   - `storage/local.py`: strict `resolve().is_relative_to(root)` traversal defense, atomic temp-file rename, all blocking filesystem IO wrapped in `asyncio.to_thread`.
   - `storage/s3.py`: `boto3` wrapped in `asyncio.to_thread`, `addressing_style='path'` when `S3_ADDRESSING_STYLE=path`, safe `Content-Type` / `Content-Disposition` set at `PUT` time (never rely on `response-*` query overrides on GET).
   - `core/security.py` (password/token/URL-signing half): `argon2-cffi` behind `async with argon2_semaphore: await asyncio.to_thread(...)` (`Semaphore(1)`) using env-tunable `ARGON2_*` params; opaque SHA-256 hashed `user_sessions.session_token_hash`; `ASSET_URL_SIGNING_KEY` HMAC-SHA256 signing `"{resource_type}:{resource_id}:{exp}"` verified via `hmac.compare_digest`.
4. **Dual-Mode Auth, CSRF & Healthcheck:** Support both `AUTH_TRANSPORT=cookie` (`HttpOnly; SameSite=Lax; Secure` + Origin CSRF check on mutations) and `AUTH_TRANSPORT=bearer` (`Authorization: Bearer`). Keep `/api/v1/health` **strictly DB-free** and uncomment the `backend.healthcheck` block in `docker-compose.yml` once `main.py` and `api/v1/health.py` land. Make `/api/v1/ready` verify DB ping, `vector` `extversion`, storage probe, and `SUPPORTED_INDEXED_EMBEDDING_DIMS` partial HNSW indexes (`ix_chunk_embeddings_hnsw_{dim}`) on `chunk_embeddings`.
5. **Local Docker Port Reminder:** Use `POSTGRES_PORT=55432` when spinning up Provena's test `postgres` if host `5432` is bound by another container. Keep all `uv`/`alembic`/`pytest`/`ruff`/`mypy` commands strictly inside `g:\programming\provena\backend` (`backend/.venv`; zero root `.venv`).

---

## Prompt 06 — P06 Object Storage, Dual-Mode Auth, main.py & Workspace Isolation

- **Status:** `DONE`
- **Date:** `2026-12-22` (`+06:00`)
- **Layer:** `[BACKEND]`
- **Summary:** Implemented the provider-agnostic `ObjectStorage` ABC (`local` atomic/traversal-safe + `s3` path-style `boto3`), password/token/HMAC URL half of `core/security.py`, dual-mode (`cookie` + Origin CSRF vs `bearer`) auth service and dependencies with the transactional `rebind_credential_owner` hook for `P07`, the `create_app()` FastAPI factory exporting `app = create_app()`, strictly DB-free `/api/v1/health`, deep `/api/v1/ready`, all 5 `/auth/*` endpoints, 4 `/workspaces` endpoints with dynamic doc counts + `403 DEMO_READ_ONLY` + orphan-free hard-delete ordering, and uncommented `backend.healthcheck` in `docker-compose.yml`. Zero `uv.lock` changes, zero BYOK AES-GCM (`P07`), `ModelRouter` (`P08`), Demo shield/seed (`P09`), ingestion (`P10`–`P13`), chat (`P16`), inspector streaming (`P17`), or `frontend/` edits.

### Exact Files Created / Modified
- **Object Storage (`ce4c58b`):**
  - `backend/src/provena/storage/__init__.py`
  - `backend/src/provena/storage/base.py` (`ObjectStorage` ABC, `ObjectMetadata`, `PresignedUpload`, `PresignedDownload`, strict `validate_storage_key`, trailing-slash `validate_storage_prefix`, `validate_presign_ttl`, `create_object_storage`)
  - `backend/src/provena/storage/local.py` (`LocalObjectStorage` with `resolve().is_relative_to(root)` traversal/symlink defense, `resolve_existing_path` helper for `P17` Range streaming, temp-file `fsync` + `Path.replace` atomic writes, `asyncio.to_thread` around all blocking IO, fail-closed `NotImplementedError` on `presign_put`/`presign_get`)
  - `backend/src/provena/storage/s3.py` (`S3ObjectStorage` with `addressing_style` + `s3v4`, disk-spooled >1 MiB `put_stream` setting `ContentType`/`ContentDisposition` at PUT time, `presign_put` returning signed forwarding headers, `presign_get` omitting `response-*` query overrides, paginated/batched `delete_prefix` raising on partial `Errors`, injectable `client` for unit tests, all blocking calls via `asyncio.to_thread`)
- **Security Primitives — Password / Token / HMAC URL Half (`52c0e19`):**
  - `backend/src/provena/core/security.py` (`build_password_hasher` fixed to Argon2id using `ARGON2_*` env params, `hash_password` / `verify_password` strictly inside `async with argon2_semaphore: await asyncio.to_thread(...)`, `MAX_PASSWORD_CHARS = 1024`, `generate_session_token` CSPRNG 32B, `hash_session_token` SHA-256, `hash_client_ip` HMAC-SHA256, `sign_resource_url_params` / `build_signed_resource_url` / `verify_resource_url_signature` binding `"{resource_type}:{resource_id}:{exp}"` with dedicated `ASSET_URL_SIGNING_KEY`, colon-delimiter rejection, constant-time `hmac.compare_digest` checked before expiry)
- **Dual-Mode Auth & Migration Hook (`cd7227e`):**
  - `backend/src/provena/auth/__init__.py`
  - `backend/src/provena/auth/service.py` (`Principal`, `SessionResult`, `RegisterResult`, `LoginResult`, module-level `rebind_credential_owner` hook, `AuthService` with anonymous bootstrap/validate, Argon2id register/login with atomic workspace + conversation + `routing_configs` + `fallback_priorities` + credential-hook migration, in-place old-anon-session revocation, concurrent duplicate-email `IntegrityError` -> `422 VALIDATION_ERROR`, uniform login `401` + lazy dummy Argon2id verify, orphan-free anonymous `logout`)
  - `backend/src/provena/auth/dependencies.py` (`SESSION_COOKIE_NAME = "provena_session"`, `set_session_cookie` / `clear_session_cookie`, strict transport-specific `extract_session_token`, exact `(scheme, hostname, port)` `verify_csrf_origin` guarding malformed port strings, right-hand `TRUSTED_PROXY_COUNT` `extract_client_ip`, `principal_owns_workspace`, `get_workspace_for_read`, `get_workspace_for_mutation`)
- **FastAPI Bootstrap & v1 Routes (`1a6c5b9`):**
  - `backend/pyproject.toml` (added `src/provena/api/**/*.py = ["TC001", "TC003"]` because FastAPI evaluates DI/Pydantic annotations at runtime)
  - `backend/src/provena/main.py` (`create_app(settings=None, *, engine=None, storage=None, auth_service=None)` + module-level `app = create_app()`, `redirect_slashes=False`, deferred `load_settings()` inside lifespan, sanitized `X-Request-ID` middleware, outermost exact-origin `CORSMiddleware`, catalog-loaded `privacy_notices`, `register_exception_handlers`)
  - `backend/src/provena/api/__init__.py`, `backend/src/provena/api/v1/__init__.py`
  - `backend/src/provena/api/deps.py` (`SettingsDep`, `DbSessionDep`, `StorageDep`, `AuthServiceDep`, `Argon2SemaphoreDep`, `HeavyTaskSemaphoreDep`, `CsrfCheckDep`, `OptionalPrincipalDep`, `PrincipalDep` — ends auth lookup read TX immediately so routes open clean write TXs)
  - `backend/src/provena/api/router.py` (`/api/v1` aggregator)
  - `backend/src/provena/api/v1/health.py` (`GET /health` strictly DB-free; `GET /ready` verifying DB ping, `pgvector` `extversion`, `SUPPORTED_INDEXED_EMBEDDING_DIMS` partial HNSW indexes on `chunk_embeddings`, and storage write/read/delete probe returning `200`/`503`)
  - `backend/src/provena/api/v1/auth.py` (`POST /auth/session`, `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`)
  - `backend/src/provena/api/v1/workspaces.py` (`GET /workspaces` with single-query aggregated `document_count`/`ready_document_count`, `POST /workspaces`, `PATCH /workspaces/{workspace_id}` respecting `model_fields_set` + `403 DEMO_READ_ONLY`, `DELETE /workspaces/{workspace_id}` running `storage.delete_prefix` before DB commit)
- **Docker Compose Healthcheck (`5d0fa2d`):**
  - `docker-compose.yml` (uncommented `backend.healthcheck` probing strictly DB-free `http://127.0.0.1:8000/api/v1/health`)
- **TDD Unit & Integration Tests (`7a9b88a`):**
  - `backend/tests/unit/test_storage_local.py`, `test_storage_s3.py`, `test_security.py`, `test_auth_service.py`, `test_health_api.py`
  - `backend/tests/integration/test_auth_and_workspaces.py` (parametrized across both `cookie` and `bearer`)
- **Progress Log (Commit 7):**
  - `progress.md` (updated `Prompt 06` tracker row + appended this section)

### Critical `P06 → P07` Contracts & Shared `app.state` Locations
- **`rebind_credential_owner` Hook Signature & Transaction Contract (`backend/src/provena/auth/service.py`):**
  ```python
  RebindCredentialOwnerHook = Callable[[AsyncSession, UUID, UUID], Awaitable[int]]

  async def rebind_credential_owner(
      session: AsyncSession,
      from_session_id: UUID,
      to_user_id: UUID,
  ) -> int:
      ...
  ```
  - Invoked by `AuthService._migrate_owner_resources(...)` **inside the active atomic `async with session.begin():` transaction** during both `POST /api/v1/auth/register` and `POST /api/v1/auth/login` (when `merge_anonymous_workspaces=True` and caller is anonymous), right after migrating `workspaces`, `conversations`, `routing_configs`, and `fallback_priorities` (dropping colliding user rows on merge).
  - Returns `int` count of rebound credentials (default `0`). Any raised exception rolls back the entire transaction (user insert, workspace/conversation/routing/fallback migrations, and old session revocation).
  - `AuthService.__init__` accepts optional `rebind_hook: RebindCredentialOwnerHook | None = None` and otherwise resolves the module-level `rebind_credential_owner` dynamically (supports both DI wiring and `monkeypatch.setattr`).
  - Old anonymous `user_sessions` rows are **revoked in place** (randomized dead `session_token_hash` + `expires_at = now - 1s`) rather than `DELETE`d so un-migrated `ON DELETE CASCADE` rows tied to `owner_session_id` are never silently wiped.
- **Shared Semaphores & Runtime State (`app.state` in `backend/src/provena/main.py` lifespan):**
  - `app.state.heavy_task_semaphore = asyncio.Semaphore(1)` (DI: `HeavyTaskSemaphoreDep`) — serialize heavy PDF parsing, upload probes, lazy page renders, and WeasyPrint subprocess exports; **never** hold across outbound HTTP or pacing sleeps.
  - `app.state.argon2_semaphore = asyncio.Semaphore(1)` (DI: `Argon2SemaphoreDep`) — serializes all `argon2-cffi` calls via `asyncio.to_thread`.
  - Other state: `app.state.settings`, `app.state.engine`, `app.state.session_factory`, `app.state.storage`, `app.state.password_hasher`, `app.state.auth_service`, `app.state.privacy_notices`.
- **CORS Headers (`main.py`):** Exact `PUBLIC_FRONTEND_ORIGIN`, `allow_credentials=(origin != "*" and auth_transport == "cookie")`, `allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-Internal-Wakeup-Token"]`, `expose_headers=["X-Request-ID", "Retry-After", "Content-Disposition"]`.
- **Approved Refinements Applied:**
  1. Explicit `expose_headers` / `allow_headers` for cross-origin `bearer` `fetch()` clients.
  2. Orphan-free storage cleanup ordering: `DELETE /workspaces/{id}` and anonymous `POST /auth/logout` invoke `storage.delete_prefix(f"workspaces/{ws_id}/")` **before** committing DB deletion so transient storage failures remain cleanly retryable.
  3. Atomic migration of `routing_configs` & `fallback_priorities` (skipping/dropping colliding `(role)` or `(role_group, priority_order)` rows on `login(merge=True)`).
  4. Concurrent duplicate-email `IntegrityError` (`sqlstate=23505`) mapped cleanly to `ProvenaValidationError` (`422 VALIDATION_ERROR`).
  5. Bugs caught by TDD & fixed: malformed port in spoofed `Origin: http://localhost:3000.evil.com` (`ValueError` → `403 FORBIDDEN`), `get_optional_principal` ending read TX immediately before route write TXs, extracting `user` scalars before `rollback()` in `AuthService.login` (preventing `MissingGreenlet`), and lexical cursor pagination in fake S3 unit test.

### Verification Commands & Pass Outputs (Captured Live Inside `backend/.venv`)
```text
TDD Red Phase (pre-implementation):
  uv run pytest tests/unit/test_storage_local.py tests/unit/test_storage_s3.py tests/unit/test_security.py tests/unit/test_auth_service.py tests/unit/test_health_api.py tests/integration/test_auth_and_workspaces.py -v
    -> 6 collection errors (ModuleNotFoundError for storage, core.security, auth, main; exit=1)

Isolated Test Postgres: pgvector/pgvector:0.8.7-pg17 on 127.0.0.1:55432
  docker compose --env-file .env.docker.example config --quiet -> compose_cfg=0
  docker compose --env-file .env.docker.example up -d --wait postgres -> Healthy (pg_up=0)
  uv run alembic upgrade head -> Running upgrade -> 0001_initial_schema (alembic_exit=0)

Final Green Verification:
  uv run pytest tests/unit tests/integration -v -> 218 passed, 1 skipped in 10.79s (pytest_exit=0)
    (1 skipped: Windows unprivileged symlink test in test_storage_local.py:178; active on Linux/Docker)
  uv run ruff check src tests                   -> All checks passed! (ruff_check=0)
  uv run ruff format --check src tests          -> 56 files already formatted (ruff_fmt=0)
  uv run mypy src/provena                       -> Success: no issues found in 36 source files (mypy=0)

Teardown & Hygiene:
  docker compose --env-file .env.docker.example down -v -> down_v_exit=0 (zero provena containers/volumes remain)
  root_venv=False
  env_files=.env.cloud.example, .env.docker.example
  source/config/test UTF-8 no-BOM & LF hygiene: 24/24 clean (only ignored __pycache__/*.pyc flagged in recursive scan)
```
*(Pre-existing `pytest-asyncio` `PytestDeprecationWarning: asyncio_default_fixture_loop_scope is unset` from `P01` remains unchanged. Zero browser automation invoked; zero `git push` executed; `frontend/` and `uv.lock` untouched.)*

### Atomic Local Commits
- **Commit 1:** `ce4c58b` — `feat(storage): add ObjectStorage ABC, atomic local adapter, and path-style S3 adapter`
- **Commit 2:** `52c0e19` — `feat(security): add semaphore-guarded Argon2id, SHA-256 session tokens, and HMAC URL signing`
- **Commit 3:** `cd7227e` — `feat(auth): add dual-mode auth service, CSRF/owner guards, and rebind_credential_owner hook`
- **Commit 4:** `1a6c5b9` — `feat(api): add create_app factory, health/ready, auth, and workspace routes`
- **Commit 5:** `5d0fa2d` — `chore(docker): enable DB-free /api/v1/health check in docker-compose.yml`
- **Commit 6:** `7a9b88a` — `test(backend): add P06 unit and dual-transport Postgres integration tests`
- **Commit 7:** `progress.md` itself lands in Commit 7 with message `docs(progress): log P06 completion and P07 handoff notes` (SHA visible in `git log`; intentionally not self-referenced here).

### Handoff Notes for `Prompt 07` (`P07`)
1. **Plug Into `rebind_credential_owner`:** Implement the BYOK AES-256-GCM envelope-crypto half inside `core/security.py` (`BYOK_KEK_KEYS`, `BYOK_ACTIVE_KEK_VERSION`, `BYOK_FINGERPRINT_KEY`, immutable AAD `owner_type:owner_id:provider_id:kek_version`, DEK re-wrap helper) and wire `rebind_credential_owner(session, from_session_id, to_user_id)` in `providers/credentials.py` (passed into `AuthService(rebind_hook=...)` in `main.py` or overriding the module hook) so anonymous→user upgrades transactionally decrypt under `session:<sid>:<provider_id>:<kek_version>` and re-wrap under `user:<uid>:<provider_id>:<kek_version>`.
2. **Handle Colliding `provider_credentials` on `login(merge=True)`:** Like `routing_configs` and `fallback_priorities`, check existing `(owner_user_id, provider_id)` rows on merge so merging a second anonymous session never triggers a unique-index `IntegrityError`.
3. **Never Map `PROVIDER_AUTH_FAILED` to `401`:** Keep using `ProviderAuthFailedError` (`502`) and `200 { ok: false, ... }` for `POST /providers/{id}/test` so frontend `bearer` sessions are never wiped.
4. **Local-Mode Range CORS Reminder (`P17`):** `CORSMiddleware` currently exposes `["X-Request-ID", "Retry-After", "Content-Disposition"]`; revisit adding `Accept-Ranges` / `Content-Range` if `P17` cross-origin `local` signed Range fetches require reading them in JS.
5. **Test-Harness Note:** When asserting HTTP `500` `ErrorEnvelope` responses via `httpx.AsyncClient(ASGITransport(...))`, pass `raise_app_exceptions=False`. Continue running all `uv`/`alembic`/`pytest`/`ruff`/`mypy` commands strictly inside `g:\programming\provena\backend` (`backend/.venv`; zero root `.venv`), using `POSTGRES_PORT=55432` if `5432` is busy.

---

## Prompt 07 — P07 BYOK Envelope Encryption & Provider Settings API

- **Status:** `DONE`
- **Date:** `2026-12-22` (`+06:00`)
- **Layer:** `[BACKEND]`
- **Summary:** Implemented AES-256-GCM BYOK envelope encryption with immutable AAD and zero-downtime KEK rotation in `core/security.py`, externalized `CatalogService` (`providers/catalog.py`), owner-scoped credential CRUD + collision-safe transactional `rebind_credential_owner` + dual-owner `rekey_credentials_to_active_kek` + SSRF-safe live `probe_provider_connection` (`providers/credentials.py`), wired `make_rebind_credential_owner_hook(keyring)` into `AuthService` (`main.py`) and updated `auth/service.py`'s fallback hook, and exposed all 8 `/api/v1/providers/*` endpoints (`api/v1/providers.py`). Zero Alembic migrations, `uv.lock`, `ModelRouter` (`P08`), Demo shield/seed (`P09`), ingestion, chat, or `frontend/` edits.

### Exact Files Created / Modified
- **Envelope Crypto & Banned-Slug Helper (`4fb7dd9`):**
  - `backend/src/provena/core/config.py` (exported public `check_banned_model_slug` helper reused by `providers/catalog.py`)
  - `backend/src/provena/core/security.py` (added `CredentialDecryptionError` uniform non-oracle error, `CredentialOwner`, `EncryptedCredentialEnvelope`, `RewrappedCredentialEnvelope`, `zero_bytearray`, `build_credential_aad`, `compute_key_metadata`, `format_masked_preview`, and hardcoded-AES-256-GCM `ByokKeyring` with `from_settings`, `encrypt_api_key`, `decrypt_api_key_bytes`, `decrypt_api_key`, `rewrap_dek_to_active_kek`, `compute_fingerprint`)
- **Catalog, Credentials, Rebind & SSRF Probe (`d46fe63`):**
  - `backend/src/provena/providers/__init__.py` (0-byte package marker)
  - `backend/src/provena/providers/catalog.py` (`CatalogService`, `load_catalog_service`, `estimate_cost_usd`, `validate_role_assignment`, `validate_fallback_item`, `privacy_notices`, `to_public_payload` stripping `auth_env_var`/`account_id_env_var` and exposing `has_system_key` bool only)
  - `backend/src/provena/providers/credentials.py` (`owner_from_principal`, `validate_custom_base_url`, `build_auth_headers`, `upsert_credential`, `delete_credential`, `rebind_credential_owner`, `make_rebind_credential_owner_hook`, `rekey_credentials_to_active_kek`, `probe_provider_connection`, `get_provider_settings`, `update_routing`, `update_fallback_order`, `get_provider_usage`)
- **Auth Hook Wiring & v1 Provider Endpoints (`67d65f6`):**
  - `backend/src/provena/auth/service.py` (module-level `rebind_credential_owner` delegates to `provena.providers.credentials.rebind_credential_owner` so direct `AuthService` callers never silently leave orphaned session-AAD ciphertext)
  - `backend/src/provena/main.py` (`create_app` accepts optional `catalog_service`/`byok_keyring`; lifespan populates `app.state.byok_keyring`, `app.state.catalog_service`, derives `privacy_notices` from `CatalogService`, and injects `rebind_hook=make_rebind_credential_owner_hook(resolved_keyring)` into `AuthService`)
  - `backend/src/provena/api/deps.py` (`get_byok_keyring`, `get_catalog_service`, `ByokKeyringDep`, `CatalogServiceDep`)
  - `backend/src/provena/api/router.py` (registered `providers.router` under `/api/v1`)
  - `backend/src/provena/api/v1/providers.py` (all 8 endpoints: `GET /providers/catalog`, `GET /providers/settings`, `PUT /providers/routing`, `PUT /providers/fallback-order`, `GET /providers/usage`, `PUT /providers/{provider_id}/credential`, `DELETE /providers/{provider_id}/credential`, `POST /providers/{provider_id}/test`)
- **TDD Unit & Integration Tests (`f76d01a`):**
  - `backend/tests/unit/test_byok_crypto.py`
  - `backend/tests/unit/test_provider_catalog.py`
  - `backend/tests/unit/test_provider_probe.py`
  - `backend/tests/integration/test_providers_api.py`
  - `backend/tests/integration/test_auth_and_workspaces.py` (updated 2 DI spy/rollback tests to pass explicit `auth_service=AuthService(..., rebind_hook=...)`)
- **Progress Log (Commit 5):**
  - `progress.md` (updated `Prompt 07` tracker row + appended this section)

### Crypto, AAD & `rebind_credential_owner` Notes
- **AAD Format (Injective & Delimiter-Safe):** `f"{owner_type}:{owner_id}:{provider_id}:{kek_version}".encode("utf-8")` bound on **both** DEK wrapping and secret ciphertext encryption; rejects `owner_type` outside `{"user", "session"}`, empty strings, whitespace, control chars, and `:` delimiter injection.
- **KEK Rotation (`v1` → `v2`):** Because `kek_version` is bound inside AAD on **both** `encrypted_dek` and `encrypted_secret`, `rewrap_dek_to_active_kek(...)` keeps the existing DEK bytes, re-wraps the DEK with a fresh 12-byte `dek_nonce` under `KEK[active] + new_aad`, and re-authenticates `encrypted_secret` with a fresh 12-byte `secret_nonce` under the same DEK + `new_aad` (preventing GCM nonce reuse). Plaintext bytes stay strictly inside a mutable `bytearray` zeroed in `finally:` — never decoded to `str`, logged, or returned. `rekey_credentials_to_active_kek(...)` handles both `owner_user_id` (`"user"`) and `owner_session_id` (`"session"`) rows and returns `rotated_count`.
- **Transactional `rebind_credential_owner(session, from_session_id, to_user_id)`:** Verified live across both `cookie` and `bearer` transports via `POST /api/v1/auth/register` and `POST /api/v1/auth/login` (`merge_anonymous_workspaces=True`). Non-colliding credentials decrypt under `session:{sid}:{pid}:{kek_version}`, register transiently via `registered_secret(...)`, re-encrypt with fresh DEK + nonces under `user:{uid}:{pid}:{active_kek_version}`, zero mutable `bytearray` buffers in `finally:`, and flush inside the caller's atomic transaction; colliding `(owner_user_id, provider_id)` rows on merge are dropped without decryption. Post-signup decrypt succeeds under `user:{id}` and fails AES-GCM verification under old `session:{sid}`.
- **Security Refinements Enforced:**
  1. `validate_custom_base_url(...)` blocks IP literals (`169.254.169.254`, `127.0.0.1`, `[::1]`, `[::ffff:127.0.0.1]`, RFC1918) **and** `localhost` / `*.localhost` even over HTTPS (`403 SSRF_BLOCKED` on `PUT /credential`); `api_key` is required on initial create (`422 VALIDATION_ERROR`); changing `custom_base_url` OR `hmac_fingerprint` resets `last_test_*`.
  2. `POST /providers/{provider_id}/test` refuses sending a saved decrypted key to an unsaved draft `custom_base_url` without a draft `api_key` (`200 { ok: false, error_code: "VALIDATION_ERROR" }`), validates SSRF before the exfil check (`200 { ok: false, error_code: "SSRF_BLOCKED" }`), releases any open DB read TX before outbound HTTP, uses `auth_header_mode` (Gemini uses `x-goog-api-key`, never `?key=`), never echoes response headers or keys, and **never returns HTTP `401`** (upstream `401/403` maps to `PROVIDER_AUTH_FAILED` inside `200 { ok: false, ... }`).
  3. All request models use `ConfigDict(extra="forbid")` and `SecretStr` for `api_key`; CSRF Origin verification guards all mutating `/providers/*` routes in `cookie` mode; `GET /providers/settings` exposes masked previews (`masked_preview`, `key_last4`) only and filters `cooldowns` strictly to `["system", caller_scope]`.

### `routing`, `fallback-order` & `usage` Contract Notes
- **`PUT /api/v1/providers/routing`:** Supports 3 core roles (`vision_parser`, `fast_router`, `final_synthesizer`) + 3 optional roles (`embedding`, `reranker`, `eval_judge`); accepts `(provider_id: null, model_id: null)` to reset a role override back to catalog default. On either explicit `embedding` assignment or reset to catalog default, compares effective `space_key` against caller-owned non-Demo workspaces (`Workspace.is_demo.is_(False)`, `embedding_profile_id IS NOT NULL`) joined to `EmbeddingProfile`, setting `workspace.reindex_required = true` and returning `{ routing_matrix, reindex_required, affected_workspace_ids }` without ever mutating Demo or another owner's workspaces. Non-catalog custom `model_id` values are permitted only on BYOK-only / `requires_custom_base_url` providers for non-`embedding` roles (banned legacy slugs always rejected); `embedding` strictly requires an enabled catalog `embedding_profiles` entry mapped into `SUPPORTED_INDEXED_EMBEDDING_DIMS`.
- **`PUT /api/v1/providers/fallback-order`:** Validates unique `priority_order >= 0`, unique `(provider_id, model_id)`, and catalog compatibility per `role_group` (`llm`, `vision`, `embedding`, `reranker`). Atomically deletes existing caller rows for `(owner, role_group)`, flushes to prevent transient unique-index collisions during reorders, inserts the new list, and commits with strict owner isolation.
- **`GET /api/v1/providers/usage`:** Accepts `window=24h|7d|30d|all` plus optional `from`/`to` ISO timestamps (`from <= to` enforced with `422`), aggregates strictly caller-owned `provider_usage_events` via SQL `GROUP BY provider_id`, and returns `{ window, totals, by_provider }`.

### Verification Commands & Pass Outputs (Captured Live Inside `backend/.venv`)
```text
TDD Red Phase (pre-implementation):
  uv run pytest tests/unit/test_byok_crypto.py tests/unit/test_provider_catalog.py tests/unit/test_provider_probe.py tests/integration/test_providers_api.py -v
    -> 4 collection errors (ImportError for AES_GCM_NONCE_BYTES, check_banned_model_slug, ByokKeyring; exit=1)

Isolated Test Postgres: pgvector/pgvector:0.8.7-pg17 on 127.0.0.1:55432
  docker compose --env-file .env.docker.example up -d --wait postgres -> Healthy (pg_up=0)
  uv run alembic upgrade head -> Running upgrade -> 0001_initial_schema (alembic_exit=0)

Final Green Verification:
  uv run pytest tests/unit tests/integration -v -> 243 passed, 1 skipped in 15.90s (pytest_exit=0)
    (1 skipped: Windows unprivileged symlink test in test_storage_local.py:178)
  uv run ruff check src tests                   -> All checks passed! (ruff_check_exit=0)
  uv run ruff format --check src tests          -> 64 files already formatted (ruff_fmt_exit=0)
  uv run mypy src/provena                       -> Success: no issues found in 40 source files (mypy_exit=0)

Teardown & Hygiene:
  docker compose --env-file .env.docker.example down -v -> down_v_exit=0 (zero provena containers/volumes remain)
  hygiene_bad= [] checked= 15 (UTF-8 no-BOM, LF-only)
  root_venv=False
```
*(Pre-existing `pytest-asyncio` `PytestDeprecationWarning: asyncio_default_fixture_loop_scope is unset` from `P01` remains unchanged. Zero browser automation invoked; zero `git push` executed; `frontend/`, Alembic migrations, and `uv.lock` untouched.)*

### Atomic Local Commits
- **Commit 1:** `4fb7dd9` — `feat(security): add AES-256-GCM BYOK envelope crypto, AAD binding, and KEK rewrap`
- **Commit 2:** `d46fe63` — `feat(providers): add catalog service, credential CRUD, SSRF probe, and rebind_credential_owner`
- **Commit 3:** `67d65f6` — `feat(api): add P07 provider/BYOK settings endpoints and wire auth keyring hook`
- **Commit 4:** `f76d01a` — `test(backend): add P07 TDD unit and Postgres integration tests`
- **Commit 5:** `progress.md` itself lands in Commit 5 with message `docs(progress): log P07 completion and P08 handoff notes` (SHA visible in `git log`; intentionally not self-referenced here).

### Handoff Notes for `Prompt 08` (`P08`)
1. **Reuse `P07` Building Blocks Directly:** Inject `CatalogService` (`app.state.catalog_service`, incl. `estimate_cost_usd(...)`, `privacy_notices()`, `get_embedding_profile_by_model(...)`, `get_model(...)`), `ByokKeyring` (`app.state.byok_keyring`), `build_auth_headers(...)`, `validate_custom_base_url(...)`, and `create_ssrf_safe_client_from_settings(...)` into `providers/adapters/*` and `providers/router.py` — do not duplicate auth-header, cost, or SSRF helpers.
2. **Decrypting Caller BYOK Keys Safely:** Load active `ProviderCredential` rows by `(owner_from_principal(principal), provider_id)`, decrypt strictly into a mutable `bytearray` via `keyring.decrypt_api_key_bytes(...)`, register transiently via `with registered_secret(key_str):` for the outbound HTTP call, and clear via `zero_bytearray(...)` in `finally:`. Never cache decrypted keys or persist them in `trace_steps` / `provider_usage_events`.
3. **Cooldown Scope & `ModelRouter` Rules:** Write cooldowns to `provider_cooldowns` using `scope_key="system"` for system free-tier keys and `scope_key=f"{owner.owner_type}:{owner.owner_id}"` for personal BYOK keys (matching `GET /providers/settings` isolation). Apply `tiktoken` (offloaded via `asyncio.to_thread`) token-budget gating before dispatch, manual L2 norm when `normalization_mode == "l2_manual"` and truncated dims `< native_dims`, OpenRouter `provider.data_collection = "deny"` when enabled by credential OR `OPENROUTER_DATA_COLLECTION_DENY`, and emit `ALL_PROVIDERS_RATE_LIMITED` with dynamic `retry_after_seconds` when exhausted.
4. **Zero Hardcoding & Python Isolation:** Keep zero model IDs, provider URLs, or pricing rates in `backend/src/`. Continue running all `uv`/`alembic`/`pytest`/`ruff`/`mypy` commands strictly inside `g:\programming\provena\backend` (`backend/.venv`; zero root `.venv`), using `POSTGRES_PORT=55432` if `5432` is busy.
