# Provena

[![CI](https://github.com/cyphex-0/provena/actions/workflows/ci.yml/badge.svg)](https://github.com/cyphex-0/provena/actions/workflows/ci.yml)
[![Security](https://github.com/cyphex-0/provena/actions/workflows/security.yml/badge.svg)](https://github.com/cyphex-0/provena/actions/workflows/security.yml)
[![E2E Live](https://github.com/cyphex-0/provena/actions/workflows/e2e-live.yml/badge.svg)](https://github.com/cyphex-0/provena/actions/workflows/e2e-live.yml)
[![Release](https://github.com/cyphex-0/provena/actions/workflows/release.yml/badge.svg)](https://github.com/cyphex-0/provena/actions/workflows/release.yml)
[![Maintenance](https://github.com/cyphex-0/provena/actions/workflows/maintenance.yml/badge.svg)](https://github.com/cyphex-0/provena/actions/workflows/maintenance.yml)
[![Live Demo](https://img.shields.io/badge/Live_Demo-provena--cyphex.vercel.app-0F766E?logo=vercel&logoColor=white)](https://provena-cyphex.vercel.app)
[![License: MIT](https://img.shields.io/badge/License-MIT-0F766E.svg)](LICENSE)

![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI 0.168+](https://img.shields.io/badge/FastAPI-0.168%2B-009688?logo=fastapi&logoColor=white)
![PostgreSQL 17 + pgvector 0.8.7](https://img.shields.io/badge/PostgreSQL_17-pgvector_0.8.7-4169E1?logo=postgresql&logoColor=white)
![Next.js 16.5](https://img.shields.io/badge/Next.js-16.5-000000?logo=nextdotjs&logoColor=white)
![Node 24.x](https://img.shields.io/badge/Node-24.x-339933?logo=nodedotjs&logoColor=white)

> **Live Demo:** [https://provena-cyphex.vercel.app](https://provena-cyphex.vercel.app) *(the Render Free API tier may take ~28–60s to wake on the first request)*

Provena is a full-stack, provider-agnostic document intelligence, multi-document cross-checking, and automated evaluation platform for digital, scanned, table-heavy, and bilingual English/Bengali PDFs. Unlike generic "chat with PDF" wrappers, Provena is built on **three non-negotiable product pillars**:

1. **Reliability (Zero-Hallucination & Multi-Document Accuracy):** Smart page-by-page ingestion (digital fast-path + Vision OCR + Bijoy/broken-CMap fallback + cross-page table stitching), hybrid search combining exact alphanumeric ID lookup (`BRPD-14`, `ERR_409_IDEMPOTENCY`) with semantic vectors, multi-hop cross-document conflict detection, and a strict abstain policy returning `Not Found` when evidence is missing.
2. **Transparency (Verifiable Provenance & Live Reasoning):** Every factual claim is backed by clickable inline citation pills (`[[cN]]`), a dual-tab Inspector pairing the original Source Inspector with a millisecond-timed **Decision Trace**, and Side-by-Side PDF/Markdown verification.
3. **Measurability (Built-In Automated Evaluation Benchmarks):** A resumable A/B Evaluation Harness running 36 golden test cases compares **Basic Vector RAG** against **Provena** across Retrieval Recall, Faithfulness, Answer Correctness, Abstain Accuracy, separated Inference Latency, and Cost — operating at `$0` on free-tier pools with automatic failover and BYOK support.

---

## Key Capabilities

### Backend Platform (`backend/`)
- **Full REST & SSE API (`9` v1 routers, `57` paths / `66` operations):** Health, Auth, Demo, Workspaces, Documents, Inspector, Chat, Evals, and Providers — locked deterministically in [contracts/openapi.snapshot.json](contracts/openapi.snapshot.json) (`v0.1.0`) and [contracts/sse-events.schema.json](contracts/sse-events.schema.json).
- **Document Ingestion & Durable Jobs:** Disk-backed streaming uploads (`direct_backend` and `presigned_s3`), magic-byte and UTF-8 validation, subprocess-isolated PDF parsing (`pypdfium2` + `pdfplumber`), Bengali Bijoy/broken-CMap triage, bilingual Vision OCR fallback, section-aware chunking, and an event-driven `SKIP LOCKED` in-process DB job runner (`JOB_RUNNER_MODE=inprocess_db`).
- **Hybrid Retrieval & Agentic RAG Chat:** Weighted Reciprocal Rank Fusion (RRF) combining `pgvector` `halfvec` HNSW search (`768`, `1024`, `1536` dims), `'simple'` full-text search, and `pg_trgm` exact-code matching, multi-hop cross-checking, conflict detection, deterministic `[[cN]]` citation verification, SSE streaming, cancellation, and Markdown / WeasyPrint Bengali PDF export.
- **Multi-Provider `ModelRouter` & BYOK Security:** Externalized [provider_catalog.json](backend/config/provider_catalog.json) (`9` providers, `20` enabled models) and [pricing_catalog.json](backend/config/pricing_catalog.json). User API keys are encrypted with AES-256-GCM envelope encryption using injective AAD (`{owner_type}:{owner_id}:{provider_id}:{kek_version}`) and key-rotation support. Outbound HTTP requests traverse DNS-pinned `SSRFGuardedTransport`.
- **Evaluation Harness & Demo Quota Shield:** Dataset import/export, resumable A/B evaluation runs with judge grading and comparison APIs, a 7-layer `DemoGuard` (optional fail-closed Cloudflare Turnstile, Postgres sliding-window rate limits with optional Redis profile, UTC daily breakers), an idempotent zero-AI Demo corpus seed CLI, and an explicit zero-polling session retention cleanup CLI (`python -m provena.auth.retention`).

### Web Workspace (`frontend/`)
All **6 Next.js 16 App Router screens** are implemented with strict TypeScript, per-request nonce CSP (`frontend/src/proxy.ts`), responsive layouts, light/dark themes, and WCAG 2.1 AA axe-core coverage:

| Route | Screen |
| :--- | :--- |
| `/` | Landing / Read-Only Demo Workspace with cached starter prompts |
| `/chat` | 3-pane Agentic Chat Workbench with inline `[[cN]]` citations, conflict badges, Source Inspector & Decision Trace |
| `/documents` | Document Library, upload dropzone, version-conflict handling, and live SSE processing queue |
| `/documents/[documentId]` | Side-by-Side PDF Inspector (`react-pdf` + synced Markdown extraction viewer) |
| `/evals` | Evaluation Dashboard with dataset import, scorecards, Recharts A/B comparison, and case trace drawer |
| `/settings` | Provider Cards, BYOK key management, routing matrix, drag-and-drop fallback priority list, and usage/quota panel |

---

## Architecture & Dual-Environment Topology

```mermaid
flowchart LR
    Browser["Browser (6 Next.js 16 Screens)"]
    Next["Next.js 16 (Local Docker / Vercel Hobby, Nonce CSP)"]
    API["FastAPI v1 API (Local Docker / Render Free, --workers 1)"]
    Jobs["Event-Driven DB Job Runner (subprocess PDF/WeasyPrint)"]
    Router["ModelRouter + Cooldown Breaker (9 Providers, 20 Models)"]
    Guard["7-Layer DemoGuard + Optional Turnstile"]
    DB[("PostgreSQL + pgvector 0.8.7 (Local PG17 / Neon Free)")]
    Store[("ObjectStorage (Local FS / S3 path-style: Neon / Supabase / R2)")]
    Redis[("Optional Redis 7 (--profile redis)")]

    Browser --> Next --> API
    API --> Guard
    Guard --> Redis
    Guard --> DB
    API --> Jobs
    Jobs --> Store
    Jobs --> DB
    Jobs --> Router
    API --> Router
    API --> Store
    API --> DB
```

| Layer | Local Docker Profile (`.env.docker`) | Cloud `$0` Profile (`.env.cloud` — Env-Only Swap) |
| :--- | :--- | :--- |
| **Database** | `pgvector/pgvector:0.8.7-pg17` (`DB_POOL_MODE=direct`, `DB_SSL_MODE=disable`) | **Neon Free** (`-pooler` `DB_POOL_MODE=pgbouncer` + `NullPool`, `DB_SSL_MODE=require`, direct URL for Alembic; live staging currently `PG18.7` with `vector 0.8.7`, `pg_trgm 1.6`, `citext 1.8`) |
| **Object Storage** | `STORAGE_BACKEND=local` (`/data/storage` + HMAC-signed Range URLs) | `STORAGE_BACKEND=s3`, `S3_ADDRESSING_STYLE=path` (Neon 5 GB Object Storage, active Supabase Storage S3, or drop-in **Cloudflare R2** env swap) |
| **Upload Path** | `UPLOAD_STRATEGY=direct_backend` (multipart stream to FastAPI) | `UPLOAD_STRATEGY=presigned_s3` (direct browser PUT bypassing Vercel's `4.5 MB` cap) |
| **Auth Transport** | `AUTH_TRANSPORT=cookie` (`HttpOnly; SameSite=Lax` + CSRF Origin check) | `AUTH_TRANSPORT=bearer` (cross-origin PSL; optional same-site custom-domain `cookie` profile documented) |
| **Backend Hosting** | Docker `backend` (`uvicorn --workers 1`, `512m` memtest verified) | **Render Free** ([render.yaml](render.yaml), DB-free `/api/v1/health`, `uvicorn --workers 1`) |
| **Frontend Hosting** | Docker `frontend` (`node:24.24-slim`, standalone) | **Vercel Hobby** (6 `NEXT_PUBLIC_*` vars only; `Node 26.x` live runtime) |
| **Bot Shield** | `TURNSTILE_MODE=off` | `TURNSTILE_MODE=optional` (uncached custom Demo queries only) |

```text
.
├── .github/
│   ├── workflows/                 # ci.yml, security.yml, e2e-live.yml, release.yml, maintenance.yml
│   ├── ISSUE_TEMPLATE/            # bug_report.yml, feature_request.yml, config.yml
│   ├── codeql/codeql-config.yml   # CodeQL paths & .agents/ exclusions
│   ├── CODEOWNERS
│   ├── dependabot.yml             # uv, npm, docker, docker-compose, github-actions
│   └── pull_request_template.md
├── backend/
│   ├── alembic/versions/          # Reversible migrations (0001, 0002; 27 tables)
│   ├── config/                    # Externalized provider_catalog.json & pricing_catalog.json
│   ├── scripts/                   # export_openapi.py, verify_catalog.py
│   ├── seed/                      # Idempotent zero-AI Demo corpus & 36-case golden eval dataset
│   ├── src/provena/               # FastAPI app, agent, auth, chat, core, db, demo, evaluation, export, ingestion, jobs, providers, retrieval, storage
│   ├── tests/                     # 43 unit, 18 integration, 3 contract, plus e2e_upstream/ mock server
│   ├── Dockerfile                 # Multi-stage non-root python:3.12-slim + Noto Sans Bengali
│   ├── pyproject.toml             # uv_build, dependencies, ruff ALL, mypy strict, pytest config
│   └── uv.lock
├── frontend/
│   ├── scripts/                   # sync-pdf-worker.mjs, start-standalone.mjs
│   ├── src/app/                   # 6 App Router screens + error/not-found/icons
│   ├── src/components/            # UI primitives & feature modules
│   ├── src/lib/                   # API client, generated OpenAPI types, CSP, Zod schemas, state
│   ├── src/tests/                 # 37 Vitest unit specs, mock-contract E2E, WCAG 2.1 AA, live E2E
│   ├── Dockerfile                 # Multi-stage non-root node:24.24-slim standalone server
│   ├── package.json
│   └── package-lock.json
├── contracts/
│   ├── openapi.snapshot.json      # Canonical OpenAPI 3.1 snapshot (v0.1.0, 57 paths / 66 ops)
│   └── sse-events.schema.json     # Draft 2020-12 JSON Schema for chat & ingestion SSE payloads
├── docs/
│   ├── master-api-contract.md     # Wire contract, auth/upload modes, and [[cN]] citation spec
│   ├── deployment-neon-render-vercel.md # Full env-only cloud cutover, R2 swap & custom-domain cookie runbook
│   ├── render-deployment.md       # Render Blueprint deployment & remote Neon migration guide
│   ├── provider-rotation-guide.md # Zero-code catalog updates, verify_catalog.py & KEK rotation
│   └── demo-video-script.md       # 60-second portfolio demo recording script & shot checklist
├── docker-compose.yml             # Local full stack (postgres, backend, frontend, optional redis)
├── docker-compose.memtest.yml     # 512 MB / 0.25 vCPU resource-cap override simulating Render Free
├── render.yaml                    # Render Free Blueprint for provena-api
├── .env.docker.example            # Local Docker env template (90 keys)
├── .env.cloud.example             # Cloud env template (86 keys; 6 NEXT_PUBLIC_* for Vercel)
├── .gitleaks.toml                 # Pinned Gitleaks CLI configuration
├── .pre-commit-config.yaml        # Local CI-parity git hooks
├── CONTRIBUTING.md
├── SECURITY.md
├── DESIGN.md
├── PRODUCT.md
└── LICENSE                        # MIT
```

---

## Tech Stack

| Layer | Technologies & Pinned Versions |
| :--- | :--- |
| **Backend Runtime** | Python `>=3.12` (`.python-version`: `3.12`), `uv` `0.14.0` (`uv_build>=0.14.0,<0.15.0`) |
| **Backend Framework** | FastAPI `>=0.168.4`, Starlette `>=0.49.1`, Uvicorn `>=0.58.0`, Pydantic v2, `pydantic-settings>=2.16.4`, `structlog>=26.1.0` |
| **Database & Search** | PostgreSQL `17` (`pgvector/pgvector:0.8.7-pg17`), `pgvector>=0.5.1`, `pg_trgm`, `citext`, SQLAlchemy `>=2` (`[asyncio]`), `asyncpg>=0.32.0`, Alembic `>=1.20.1` |
| **Storage & Security** | Local FS + S3 (`boto3>=1.45.6`, path-style `s3v4`), `cryptography>=51.0.1` (`AES-256-GCM`), `argon2-cffi>=25.1.0`, `httpx>=0.29.0` |
| **Documents & Export** | `pypdfium2>=5.16.0`, `pdfplumber>=0.11.11`, `Pillow>=13.0.0`, `charset-normalizer>=3.5.3`, `tiktoken>=0.14.0`, `markdown-it-py>=4.4.0`, `nh3>=0.3.8`, `jinja2>=3.1.6`, `weasyprint>=70.0` (`fonts-noto-core`) |
| **Frontend** | Node.js `24.x` (`node:24.24-slim`), Next.js `16.5.3` (Turbopack), React `19.3.1`, TypeScript `^5` (`strict`), Tailwind CSS `4.3.5` |
| **Frontend Libraries** | TanStack Query `^5.108.9`, Zustand `^5.1.1`, Zod `^4.6.7`, `react-pdf` `11.1.0`, `pdfjs-dist` `6.5.438`, Recharts `^3.11.3`, `@dnd-kit/*`, `@marsidev/react-turnstile`, `react-markdown`, `rehype-sanitize`, `remark-gfm`, `radix-ui`, `sonner` |
| **Testing & Quality** | `pytest>=9.2.0`, `pytest-asyncio>=1.5.0`, `hypothesis>=6.177.1`, `respx>=0.23.1`, `ruff>=0.17.8` (`ALL`), `mypy>=2.5.0` (`strict`), Vitest `^5.1.2`, Playwright `^1.66.1`, `@axe-core/playwright` `^4.14.1`, ESLint `^10`, Prettier `^3.10.3`, `openapi-typescript` `^7.13.0` |
| **Deployment** | Docker Compose, Render Free ([render.yaml](render.yaml)), Vercel Hobby, Neon Postgres 17 + S3-compatible object storage, optional Redis `7-alpine` |

---

## Quick Start & Local Development

### Prerequisites
- **[Docker Desktop](https://www.docker.com/)** (runs `pgvector/pgvector:0.8.7-pg17` and optional full stack)
- **[`uv`](https://docs.astral.sh/uv/)** (Python `3.12`)
- **Node.js `24.x`** and **npm**

### Option A: 1-Command Local Docker Quickstart

> First copy [.env.docker.example](.env.docker.example) to `.env.docker` (gitignored) and replace every `CHANGE_ME_*` placeholder using Python `secrets` inside `backend/` (see generators below — do not use `openssl` on Windows). The containers intentionally do **not** run migrations or seeding automatically at boot.

**Generate secrets (run inside `backend/` after `uv sync --frozen`):**
```bash
cp .env.docker.example .env.docker
cd backend
uv sync --frozen
uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
uv run python -c "import base64, secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"
cd ..
```

**1-command boot + migrate + zero-AI Demo seed:**
- **macOS / Linux (Bash):**
  ```bash
  docker compose --env-file .env.docker up -d --build --wait && docker compose --env-file .env.docker exec backend alembic upgrade head && docker compose --env-file .env.docker exec backend python seed/seed_demo.py
  ```
- **Windows PowerShell 5.1:**
  ```powershell
  docker compose --env-file .env.docker up -d --build --wait; if ($LASTEXITCODE -eq 0) { docker compose --env-file .env.docker exec backend alembic upgrade head }; if ($LASTEXITCODE -eq 0) { docker compose --env-file .env.docker exec backend python seed/seed_demo.py }
  ```

*(Optional)* Simulate Render Free 512 MB / 0.25 vCPU caps:
```bash
docker compose --env-file .env.docker -f docker-compose.yml -f docker-compose.memtest.yml up -d
```
*(Optional)* Enable Redis rate limiting with `--profile redis` and `REDIS_URL=redis://redis:6379/0`.

### Option B: Local Host Development (`uv` + `npm` + Postgres container)

Start only Postgres:
```bash
docker compose --env-file .env.docker up -d --wait postgres
```

`Settings` reads strictly from process environment variables (`env_file=None`). Export your local values (pointing DB host to `127.0.0.1`) and run migrations, seed, and FastAPI:

**Windows PowerShell 5.1:**
```powershell
cd backend
$env:APP_ENV = "development"
$env:PUBLIC_FRONTEND_ORIGIN = "http://localhost:3000"
$env:PUBLIC_BACKEND_ORIGIN = "http://localhost:8000"
$env:DATABASE_URL = "postgresql+asyncpg://provena:<POSTGRES_PASSWORD>@127.0.0.1:5432/provena"
$env:DATABASE_URL_DIRECT = $env:DATABASE_URL
$env:DB_POOL_MODE = "direct"
$env:DB_SSL_MODE = "disable"
$env:STORAGE_BACKEND = "local"
$env:LOCAL_STORAGE_PATH = "$env:TEMP\provena-storage"
$env:ASSET_URL_SIGNING_KEY = "<32B_TOKEN>"
$env:BYOK_KEK_KEYS = '{"v1":"<BASE64_32B_KEY>"}'
$env:BYOK_ACTIVE_KEK_VERSION = "v1"
$env:BYOK_FINGERPRINT_KEY = "<32B_TOKEN>"

uv run alembic upgrade head
uv run python seed/seed_demo.py
uv run uvicorn provena.main:app --host 127.0.0.1 --port 8000 --workers 1
```

**macOS / Linux (Bash):**
```bash
cd backend
export APP_ENV=development
export PUBLIC_FRONTEND_ORIGIN=http://localhost:3000
export PUBLIC_BACKEND_ORIGIN=http://localhost:8000
export DATABASE_URL="postgresql+asyncpg://provena:<POSTGRES_PASSWORD>@127.0.0.1:5432/provena"
export DATABASE_URL_DIRECT="$DATABASE_URL"
export DB_POOL_MODE=direct DB_SSL_MODE=disable
export STORAGE_BACKEND=local LOCAL_STORAGE_PATH=/tmp/provena-storage
export ASSET_URL_SIGNING_KEY="<32B_TOKEN>"
export BYOK_KEK_KEYS='{"v1":"<BASE64_32B_KEY>"}'
export BYOK_ACTIVE_KEK_VERSION=v1
export BYOK_FINGERPRINT_KEY="<32B_TOKEN>"

uv run alembic upgrade head
uv run python seed/seed_demo.py
uv run uvicorn provena.main:app --host 127.0.0.1 --port 8000 --workers 1
```

In a second terminal, start the Next.js frontend:
```bash
cd frontend
npm ci
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 npm run dev
```

Verify the stack:
- `GET http://127.0.0.1:8000/api/v1/health` — DB-free liveness probe
- `GET http://127.0.0.1:8000/api/v1/ready` — DB, `pgvector`, HNSW index, and storage readiness probe
- `GET http://127.0.0.1:8000/api/v1/demo` — seeded Demo corpus overview (`0` live AI calls)
- `http://localhost:3000` — Next.js web workspace

---

## Configuration & Environment Variables

Full templates live in [.env.docker.example](.env.docker.example) (`90` keys, local Compose + cookie mode) and [.env.cloud.example](.env.cloud.example) (`86` keys, Neon + S3 + Render + Vercel bearer mode). Backend `Settings` defines **80** fields validated fail-closed at startup.

### Core Backend Settings (`backend/` & `render.yaml`)

| Group | Key Variables | Required / Default | Notes |
| :--- | :--- | :--- | :--- |
| **App & Origins** | `APP_ENV`, `PUBLIC_FRONTEND_ORIGIN`, `PUBLIC_BACKEND_ORIGIN`, `INTERNAL_WAKEUP_TOKEN` | `development`, localhost defaults, `None` | Exact CORS origin required in `production` (never `*`) |
| **Database** | `DATABASE_URL`, `DATABASE_URL_DIRECT`, `DB_POOL_MODE`, `DB_SSL_MODE`, `SUPPORTED_INDEXED_EMBEDDING_DIMS`, `HNSW_MAX_SCAN_TUPLES` | DSNs **required**; `direct`, `disable`, `[768,1024,1536]`, `20000` | Use `pgbouncer` + `require` on Neon/cloud; `DATABASE_URL_DIRECT` is strictly for Alembic/DDL |
| **Storage & Upload** | `STORAGE_BACKEND`, `LOCAL_STORAGE_PATH`, `ASSET_URL_SIGNING_KEY`, `S3_ENDPOINT_URL`, `S3_ADDRESSING_STYLE`, `S3_BUCKET`, `S3_REGION`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `UPLOAD_STRATEGY`, `PRESIGN_EXPIRES_SECONDS` | `local`, `/data/storage`, `direct_backend`, `900` | `ASSET_URL_SIGNING_KEY` (32B+) required in `local`; all 5 `S3_*` vars required in `s3` |
| **Auth & Sessions** | `AUTH_TRANSPORT`, `COOKIE_DOMAIN`, `COOKIE_SECURE`, `SESSION_TTL_HOURS`, `ANON_SESSION_RETENTION_DAYS`, `TRUSTED_PROXY_COUNT`, `ARGON2_MEMORY_COST_KIB`, `ARGON2_TIME_COST`, `ARGON2_PARALLELISM` | `cookie`, `None`, `false`, `168`, `14`, `0`, `65536`, `3`, `4` | Cross-origin Vercel ↔ Render uses `bearer` + `COOKIE_SECURE=true` + `19456` KiB Argon2 |
| **BYOK & SSRF** | `BYOK_KEK_KEYS`, `BYOK_ACTIVE_KEK_VERSION`, `BYOK_FINGERPRINT_KEY`, `ALLOW_PRIVATE_CUSTOM_ENDPOINTS`, `ALLOW_HTTP_CUSTOM_ENDPOINTS` | Keyring/version/fingerprint **required**; flags `false` | JSON map `{"v1":"<base64-32B>"}`; fingerprint key must be 32B+ |
| **Jobs & PDF** | `JOB_RUNNER_MODE`, `WEB_CONCURRENCY`, `MAX_CONCURRENT_INGEST_JOBS`, `JOB_LEASE_SECONDS`, `JOB_HEARTBEAT_SECONDS`, `PDF_ISOLATION_MODE`, `EXPORT_PDF_TIMEOUT_SECONDS`, `REDIS_URL` | `inprocess_db`, `1`, `1`, `120`, `20`, `subprocess`, `45`, `None` | Boot guard rejects `WEB_CONCURRENCY > 1` in `inprocess_db` mode |
| **Ingestion** | `MAX_UPLOAD_SIZE_MB`, `MAX_FILES_PER_BATCH`, `MAX_TOTAL_PAGES_PER_DOC`, `MAX_VISION_PAGES_PER_JOB`, `VISION_MAX_IMAGE_DIM_PX`, `VISION_RPM_PACING_MS`, `BIJOY_DETECTION_MODE`, `BIJOY_CONVERTER_HOOK_ENABLED` | `50`, `10`, `200`, `40`, `1600`, `4500`, `vision_fallback`, `false` | Tuned lower in `render.yaml` (`150` pages, `20` vision pages, `1400` px) |
| **Demo & Turnstile** | `DEMO_RATE_LIMIT_SESSION_PER_HOUR`, `DEMO_RATE_LIMIT_IP_PER_HOUR`, `DEMO_GLOBAL_DAILY_QUERIES`, `DEMO_GLOBAL_DAILY_TOKENS`, `DEMO_MAX_CONCURRENT_PER_SESSION`, `DEMO_MAX_CONCURRENT_GLOBAL`, `DEMO_MAX_PROMPT_CHARS`, `DEMO_MAX_HOPS`, `DEMO_MAX_OUTPUT_TOKENS`, `DEMO_CACHE_TTL_SECONDS`, `TURNSTILE_MODE`, `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY` | `60`, `120`, `5000`, `2000000`, `2`, `10`, `1500`, `2`, `1200`, `86400`, `off` | Populate Turnstile keys **before** enabling `TURNSTILE_MODE=optional` |
| **AI Catalog & Keys** | `PROVIDER_CATALOG_PATH`, `PRICING_CATALOG_PATH`, `SYSTEM_GEMINI_API_KEY`, `SYSTEM_OPENROUTER_API_KEY`, `SYSTEM_GROQ_API_KEY`, `SYSTEM_CF_ACCOUNT_ID`, `SYSTEM_CF_API_TOKEN`, `SYSTEM_JINA_API_KEY`, `SYSTEM_COHERE_API_KEY`, `OPENROUTER_DATA_COLLECTION_DENY` | JSON catalog paths; all keys optional (`None`); `false` | System keys stay strictly on backend / Render secrets |
| **Retrieval** | `RETRIEVAL_RRF_K`, `RETRIEVAL_WEIGHT_SEMANTIC`, `RETRIEVAL_WEIGHT_FTS`, `RETRIEVAL_WEIGHT_EXACT_CODE`, `RETRIEVAL_DIVERSITY_MAX_PER_DOC`, `RETRIEVAL_CANDIDATE_POOL_SIZE` | `60`, `1.0`, `1.0`, `1.5`, `2`, `50` | Controls weighted RRF fusion and per-doc diversity cap |

### Compose-Only Postgres Init Variables (`.env.docker.example`)
`POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_PORT` (default `5432`).

### Frontend Public Variables (`frontend/` & Vercel — Strictly These 6 Only)
| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `NEXT_PUBLIC_API_BASE_URL` | `""` (Compose: `http://localhost:8000`) | Backend API origin or relative prefix |
| `NEXT_PUBLIC_AUTH_TRANSPORT` | `cookie` | `cookie` (same-site local) or `bearer` (cross-origin Vercel ↔ Render) |
| `NEXT_PUBLIC_UPLOAD_STRATEGY` | `direct_backend` | `direct_backend` or `presigned_s3` |
| `NEXT_PUBLIC_S3_ORIGIN` | `""` | Allowed S3 origin for CSP `connect-src` / `img-src` when presigned |
| `NEXT_PUBLIC_TURNSTILE_MODE` | `off` | `off` or `optional` |
| `NEXT_PUBLIC_TURNSTILE_SITE_KEY` | `""` | Cloudflare Turnstile public site key |

> **Never** pass backend secrets, DSNs, `SYSTEM_*` keys, or `BYOK_*` keys to `frontend/` or Vercel.

---

## Quality Checks & Testing

These commands match [.github/workflows/ci.yml](.github/workflows/ci.yml) and [.github/workflows/e2e-live.yml](.github/workflows/e2e-live.yml) 1:1.

### Backend (`cd backend`)
```bash
uv sync --frozen
uv run --frozen ruff check src tests seed alembic scripts
uv run --frozen ruff format --check src tests seed alembic scripts
uv run --frozen mypy src/provena
uv run --frozen python scripts/verify_catalog.py
uv run --frozen python scripts/export_openapi.py --check
uv run --frozen pytest tests/unit tests/contract/test_openapi_snapshot.py -v
```
With PostgreSQL `pgvector/pgvector:0.8.7-pg17` running and `DATABASE_URL_DIRECT` exported:
```bash
uv run --frozen alembic upgrade head
uv run --frozen alembic check
uv run --frozen alembic downgrade base && uv run --frozen alembic upgrade head
uv run --frozen python seed/seed_demo.py
uv run --frozen pytest tests/contract tests/integration -v
```
Periodic retention cleanup CLI (dry-run by default):
```bash
uv run --frozen python -m provena.auth.retention --dry-run --prune-expired-demo-buckets
```

### Frontend (`cd frontend`)
```bash
npm ci
npm run check:pdf-worker
npm run lint
npm run format:check
npm run typecheck
npm run generate:api && git diff --exit-code -- src/lib/api/generated/schema.d.ts
npm test
npm run build
npm run test:e2e
```

### Full-Stack Live E2E (Mock Upstream)
Uses [docker-compose.e2e.yml](backend/tests/e2e_upstream/docker-compose.e2e.yml) (test-only; never used in production):
```bash
docker compose --project-directory . --env-file .env.docker \
  -f docker-compose.yml -f backend/tests/e2e_upstream/docker-compose.e2e.yml up -d --build --wait
cd frontend && PLAYWRIGHT_LIVE=1 npx playwright test src/tests/e2e/live --reporter=list
```

---

## CI/CD, Security & Deployment

| Workflow | Trigger | Purpose |
| :--- | :--- | :--- |
| [ci.yml](.github/workflows/ci.yml) | PR / push to `main`, `workflow_dispatch` | Path-filtered backend quality & integration (`pgvector:0.8.7-pg17` + WeasyPrint Bengali libs), frontend quality/unit/build, Playwright mock-contract + WCAG 2.1 AA, Docker/Compose smoke, and `ci-gate` aggregator |
| [security.yml](.github/workflows/security.yml) | PR / push to `main`, weekly Mon `04:00 UTC`, `workflow_dispatch` | CodeQL (`python`, `javascript-typescript`), `pip-audit`, `npm audit`, pinned SHA-256-verified Gitleaks CLI (`.gitleaks.toml`), Hadolint, and Trivy FS/misconfig scan |
| [e2e-live.yml](.github/workflows/e2e-live.yml) | Push to `main`, weekly Mon `03:00 UTC`, `workflow_dispatch` | Boots full Compose stack with mock upstream and runs Playwright live Flows 1–8 |
| [release.yml](.github/workflows/release.yml) | Tag `v*.*.*`, `workflow_dispatch` | Verifies tag & gates, publishes `ghcr.io/cyphex-0/provena-api` & `provena-web` with SBOM + build provenance attestations, creates GitHub Release with contract snapshots & `SHA256SUMS.txt`, and runs optional `production` smoke checks |
| [maintenance.yml](.github/workflows/maintenance.yml) | Weekly Sun `05:00 UTC`, `workflow_dispatch` | Runs `provena.auth.retention` (`--dry-run` on schedule; skips cleanly if `production` secrets are not yet configured) |

**Cloud Deployment:**
- **Backend API:** Render Blueprint ([render.yaml](render.yaml), `autoDeployTrigger: commit` on `main`, `healthCheckPath: /api/v1/health`). Full runbook: [docs/render-deployment.md](docs/render-deployment.md).
- **Frontend UI:** Vercel Git integration (`output: process.env.VERCEL ? undefined : "standalone"` in `frontend/next.config.ts`). Set only the 6 `NEXT_PUBLIC_*` vars.
- **Database & Storage:** Neon Postgres 17 (`pgvector 0.8.7`) + S3-compatible object storage (path-style `s3v4`).
- **Dependency Updates:** Grouped weekly Dependabot rules for `uv`, `npm`, `docker`, `docker-compose`, and `github-actions` in [.github/dependabot.yml](.github/dependabot.yml). All third-party GitHub Actions are pinned to full 40-character commit SHAs.

---

## Governance, Documentation & License

- [CONTRIBUTING.md](CONTRIBUTING.md) — Local setup, CI-parity commands, contract/migration rules, and commit conventions
- [SECURITY.md](SECURITY.md) — Private vulnerability reporting and defense-in-depth overview
- [docs/master-api-contract.md](docs/master-api-contract.md) — Frozen REST/SSE contract and `[[cN]]` citation specification
- [docs/deployment-neon-render-vercel.md](docs/deployment-neon-render-vercel.md) — Env-only cutover runbook (Neon, Object Storage / Supabase S3 / R2, Render Free, Vercel Hobby, Turnstile, custom-domain `cookie` profile)
- [docs/render-deployment.md](docs/render-deployment.md) — Render Blueprint setup, remote Neon migration/seed, and smoke-check runbook
- [docs/provider-rotation-guide.md](docs/provider-rotation-guide.md) — Zero-code `provider_catalog.json` / `pricing_catalog.json` updates, `verify_catalog.py --strict`, privacy/quota toggles, and zero-downtime `BYOK_KEK_KEYS` rotation
- [docs/demo-video-script.md](docs/demo-video-script.md) — 60-second portfolio demo recording script & shot checklist
- [DESIGN.md](DESIGN.md) & [PRODUCT.md](PRODUCT.md) — Design system and product specifications
- `implementation.md` — Local-only master architecture blueprint (gitignored; not tracked on GitHub)
- [LICENSE](LICENSE) — MIT License © 2026 `cyphex-0`
