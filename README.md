# Provena

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.168%2B-009688?logo=fastapi&logoColor=white)
![PostgreSQL 17 + pgvector](https://img.shields.io/badge/PostgreSQL_17-pgvector_0.8.7-4169E1?logo=postgresql&logoColor=white)
![Next.js 16](https://img.shields.io/badge/Next.js-16.5-000000?logo=nextdotjs&logoColor=white)
![Status](https://img.shields.io/badge/status-active_development_(backend_P00--P10)-0F766E)

Provena is a provider-agnostic document intelligence and multi-document cross-checking platform designed for grounded analysis over digital, scanned, and bilingual English/Bengali PDFs. Its architecture combines evidence-backed citations (`[[cN]]`), Bring-Your-Own-Key (BYOK) multi-provider routing with automatic failover, and an automated A/B evaluation harness measuring retrieval recall, faithfulness, answer correctness, abstention accuracy, latency, and cost.

The repository is under active phased development. The **backend foundation (`P00`–`P10`)** is implemented, migrated, and verified against PostgreSQL 17 + `pgvector` (`350 passed, 1 skipped`, `mypy --strict` green across `57` source files). Document parsing pipelines, agentic RAG chat endpoints, automated evaluation runners, and the Next.js workspace UI (`P11`–`P34`) are scheduled next.

---

## Implementation Status & Roadmap

| Phase Range | Area | Status | Summary |
| :--- | :--- | :--- | :--- |
| `P00`–`P03` | Foundation & Frozen Contracts | **Done** | Monorepo layout (`backend/`, `frontend/`), `uv` + `npm` lockfiles, dual-environment Compose (`docker-compose.yml`, `docker-compose.memtest.yml`), frozen REST/SSE contracts (`docs/master-api-contract.md`, `contracts/sse-events.schema.json`). |
| `P04` | Core Platform & Externalized Catalogs | **Done** | Fail-closed Pydantic settings, redacted `structlog` logging, 24-code error envelope, DNS-pinned `SSRFGuardedTransport`, Unicode/Bengali text validation, JSON-schema-validated `provider_catalog.json` & `pricing_catalog.json`. |
| `P05` | Async DB Engine & Schema | **Done** | Dual pooled/direct SQLAlchemy 2.x async engine, Neon/PgBouncer DSN sanitizer, `SET LOCAL hnsw.iterative_scan` helper, reversible Alembic migrations (`0001`, `0002`) covering **27 application tables** with `pgvector` `halfvec` partial expression HNSW indexes (`768`, `1024`, `1536`). |
| `P06` | Storage, Auth & Workspaces | **Done** | `ObjectStorage` abstraction (`LocalObjectStorage` + path-style `S3ObjectStorage`), dual-mode `cookie`/`bearer` auth with exact-origin CSRF, Argon2id behind `Semaphore(1)`, HMAC URL signer, atomic anonymous-to-account migration, DB-free `/api/v1/health`, deep `/api/v1/ready`, Workspace CRUD. |
| `P07` | BYOK Crypto & Provider Settings API | **Done** | Hardcoded `AES-256-GCM` envelope keyring with injective AAD and KEK rewrap, SSRF-guarded endpoint validation, saved-key exfiltration guard on `/test`, and all 8 `/api/v1/providers/*` endpoints. |
| `P08` | Multi-Provider `ModelRouter` | **Done** | Config-driven routing across **9 catalog providers** and **6 concrete adapters**, offline-safe `tiktoken` token-budget gating, DB-backed scoped exponential cooldowns, strict same-`space_key` embedding isolation, graceful rerank fallback, pre-first-chunk stream failover. |
| `P09` | Demo Quota Shield & Static Seed | **Done** | 7-layer `DemoGuard`, fail-closed optional Cloudflare Turnstile, dual-bucket sliding-window rate limiter (`pg_advisory_xact_lock` / optional Redis Lua), `GET /api/v1/demo`, and idempotent zero-AI seed CLI (`4` PDFs, `2` PNG assets, `3` cached starters, `36` golden eval cases, `2` static fixture runs). |
| `P10` | Upload Validation, Document Library & Sample Cloner | **Done** | Disk-backed streaming uploads (`direct_backend` & `presigned_s3`), magic-byte & Bengali UTF-8 sniffing, lock/semaphore-serialized `pypdfium2` probe, active-only dedup/version conflict, Document Library CRUD/bulk/facets, and zero-quota `POST /workspaces/{id}/load-sample` cloner. |
| `P11`–`P13` | Ingestion & Durable Job Runner | **Next** | Isolated digital parser, Bengali Bijoy/broken-CMap detection, cross-page table stitching, bilingual Vision OCR, chart crops, section-aware chunking, blue/green re-indexing, `SKIP LOCKED` event-driven job runner, ingestion SSE. |
| `P14`–`P18` | Retrieval, Agentic Chat, Inspector & Evals | **Planned** | Hybrid `halfvec` + `'simple'` FTS + `pg_trgm` RRF search with diversity cap, multi-hop cross-check & conflict matrix, deterministic `[[cN]]` citation verifier, live chat SSE, WeasyPrint Bengali PDF export, resumable A/B eval harness. |
| `P19` | Backend Freeze & OpenAPI Snapshot | **Planned** | Full backend suite + deterministic export replacing the placeholder `contracts/openapi.snapshot.json`. |
| `P20`–`P29` | Next.js Workspace UI | **Planned** | Landing/Demo view, 3-pane Chat Workbench, Dual-Tab Source Inspector & Decision Trace, Document Library queue, Side-by-Side PDF Inspector, Evaluation Dashboard, Provider/BYOK Settings (`frontend/` currently contains the Next.js 16 scaffold only). |
| `P30`–`P34` | Integration, Hardening & Cloud Dry-Run | **Planned** | Full-stack Docker wiring, Playwright E2E journeys, 512 MB RAM profiling (`docker-compose.memtest.yml`), security/abuse audit, Neon + Render + Vercel env-only deployment dry-run. |

---

## System Architecture

Solid boxes are implemented today (`P00`–`P10`); dashed boxes represent planned Track 1–2 components (`P11`–`P29`).

```mermaid
flowchart LR
    Client["Web / API Client (Next.js scaffold)"]
    Auth["Dual-Mode Auth + CSRF (cookie or bearer)"]
    API["FastAPI v1 Layer (29 live routes / 66 contract)"]
    Guard["7-Layer DemoGuard + Turnstile"]
    Router["ModelRouter + Cooldown Breaker"]
    Adapters["6 Adapters (9 catalog providers)"]
    Upload["Streaming Upload Validation + pypdfium2 Probe"]
    Cloner["Zero-Quota Sample Pack Cloner"]
    DB[("PostgreSQL 17 + pgvector 0.8.7 (27 tables, HNSW)")]
    Store[("ObjectStorage (Local FS or S3 s3v4)")]
    Redis[("Optional Redis 7 (profile: redis)")]
    Planned["Planned P11-P18: Ingestion Runner, Hybrid RAG, SSE Chat, Eval Harness"]

    Client --> Auth --> API
    API --> Guard
    Guard --> Redis
    Guard --> DB
    API --> Upload --> Store
    Upload --> DB
    API --> Cloner --> Store
    Cloner --> DB
    API --> Router --> Adapters
    Router --> DB
    API -.-> Planned
    Planned -.-> Router
    Planned -.-> DB
    Planned -.-> Store
```

---

## Engineering & Security Highlights

- **Zero-Hardcode Multi-Provider Routing ([router.py](backend/src/provena/providers/router.py), [provider_catalog.json](backend/config/provider_catalog.json)):** Provider endpoints, capability flags, free-tier privacy notices, token limits, and pricing metadata live exclusively in external JSON catalogs validated at startup via Draft 2020-12 JSON Schema. Six concrete adapters (`GeminiAdapter`, `OpenAICompatAdapter`, `AnthropicAdapter`, `CloudflareEmbedAdapter`, `JinaAdapter`, `CohereRerankAdapter`) serve 9 catalog providers, including OpenRouter `data_collection="deny"` opt-in, `x-goog-api-key` header auth (never query params), offline-safe `tiktoken` (`input + max_output_tokens`) gating, atomic `ON CONFLICT` cooldown backoff, and strict same-`space_key` isolation on embeddings so vectors from incompatible spaces are never mixed.
- **BYOK Envelope Encryption ([credentials.py](backend/src/provena/providers/credentials.py)):** User-supplied API keys use hardcoded `AES-256-GCM` envelope encryption with per-record DEKs and fresh 12-byte nonces. Injective AAD (`{owner_type}:{owner_id}:{provider_id}:{kek_version}`) binds both DEK and ciphertext to the owning user/session and provider, preventing cross-owner or cross-provider swap attacks. Key rotation rewraps DEKs via zeroed mutable `bytearray` buffers without decoding plaintext to `str`. Refcounted `registered_secret` hooks and regex processors scrub secrets before structured logs or error envelopes leave the process.
- **SSRF & Streaming Upload Defense ([http_client.py](backend/src/provena/core/http_client.py), [validation.py](backend/src/provena/ingestion/validation.py)):** Outbound HTTP requests traverse `SSRFGuardedTransport`, which resolves DNS once, blocks loopback/private/link-local/metadata/IPv4-mapped/6to4/Teredo/NAT64 addresses and redirects, and dials the pinned IP while preserving SNI and `Host`. Probe endpoints reject draft URL overrides with saved keys (preventing key exfiltration) and never return HTTP `401` on upstream auth failures (`502 PROVIDER_AUTH_FAILED` or `200 ok: false` on `/test`). Uploads stream to disk-backed temp files (never buffering 50 MB in RAM), enforce magic-byte and Bengali UTF-8 boundary-safe sniffing, emit RFC 5987 safe `Content-Disposition` headers, verify S3 object headers/size/SHA-256 on `commit-upload` with immediate deletion on failure, and serialize `pypdfium2` integrity probing behind a lock and semaphore.
- **PgBouncer / Neon-Safe PostgreSQL + `pgvector` ([session.py](backend/src/provena/db/session.py), [0001_initial_schema.py](backend/alembic/versions/0001_initial_schema.py)):** Separate runtime (`DATABASE_URL`) and migration (`DATABASE_URL_DIRECT`, fail-closed) DSNs strip `sslmode`/`channel_binding` cleanly and attach `ssl.create_default_context()` under `DB_SSL_MODE=require`. In `pgbouncer` mode, SQLAlchemy uses `NullPool`, disabled asyncpg/SQLAlchemy statement caches, and UUID prepared statement names. `chunk_embeddings` uses narrow 5-column packing with a composite FK enforcing dimension parity, partial expression `halfvec` HNSW indexes for `768`, `1024`, and `1536` dims, and a shared KNN helper running transaction-local `SET LOCAL hnsw.iterative_scan`. Short-lived DB transactions are explicitly closed before outbound HTTP, storage streaming, or PDF probing.
- **7-Layer Demo Quota Shield ([guard.py](backend/src/provena/demo/guard.py), [0002_demo_rate_limit_buckets.py](backend/alembic/versions/0002_demo_rate_limit_buckets.py)):** Protects public demo traffic through read-only demo enforcement (`403 DEMO_READ_ONLY`), zero-call cached starter playback, execution ceilings, fail-closed optional Cloudflare Turnstile verification, session/global concurrency caps with unconditional `finally:` release, dual-bucket hourly sliding-window rate limits (`pg_advisory_xact_lock` in Postgres by default, lazy-imported Redis Lua script optional), and atomic UTC-midnight global daily query/token breakers.

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend API** | Python `>=3.12` (`uv` / `uv_build`), FastAPI `>=0.168`, Uvicorn, Starlette `>=0.49.1`, Pydantic v2, `pydantic-settings`, `structlog` |
| **Database & Search** | PostgreSQL 17 (`pgvector/pgvector:0.8.7-pg17`), `pgvector`, `pg_trgm`, `citext`, `'simple'` FTS, SQLAlchemy 2.x async, `asyncpg`, Alembic `>=1.20` |
| **Storage & Security** | Local atomic filesystem + S3 (`boto3`, path-style `s3v4`), `cryptography` (`AES-256-GCM`), `argon2-cffi`, `httpx` (DNS-pinned transport) |
| **Document Tooling** *(installed; pipelines in `P11`–`P17`)* | `pypdfium2`, `pdfplumber`, `Pillow`, `charset-normalizer`, `tiktoken`, `markdown-it-py`, `nh3`, `jinja2`, `weasyprint` (`fonts-noto-core` / `Noto Sans Bengali` in Docker) |
| **Frontend** *(scaffold only; UI in `P20`–`P29`)* | Next.js `16.5.3`, React `19.3.1`, TypeScript 5, Tailwind CSS `4.3.3`, ESLint 10, Prettier, Vitest, Playwright |
| **Testing & Quality** | `pytest`, `pytest-asyncio`, `respx`, `hypothesis`, `ruff` (`select = ["ALL"]`), `mypy` (`strict = true`) |
| **Infrastructure** | Docker Compose (`postgres`, `backend`, `frontend`, optional `redis` profile), Render/Vercel/Neon cloud env template |

---

## Repository Layout

```text
.
├── .env.docker.example              # Local Docker template (cookie auth, local storage, direct uploads)
├── .env.cloud.example               # Cloud template (Neon + S3 presigned + Render + Vercel bearer auth)
├── docker-compose.yml               # Local stack (postgres 17+pgvector, backend, frontend, optional redis)
├── docker-compose.memtest.yml       # 512 MB / 0.25 vCPU override simulating constrained free-tier hosting
├── contracts/
│   ├── openapi.snapshot.json        # Placeholder until P19 exports the live FastAPI OpenAPI 3.1 schema
│   └── sse-events.schema.json       # Draft 2020-12 JSON Schema for chat & ingestion SSE payloads
├── docs/
│   └── master-api-contract.md       # Frozen 66-route REST, SSE, and [[cN]] citation wire contract
├── frontend/                        # Next.js 16 + Tailwind v4 scaffold (UI screens planned in P20-P29)
│   ├── Dockerfile
│   └── package.json
└── backend/
    ├── Dockerfile                   # Non-root python:3.12-slim + Noto Sans Bengali + locked --workers 1
    ├── pyproject.toml               # uv_build, dependencies, ruff ALL, mypy strict, pytest config
    ├── alembic/versions/            # Reversible migrations (0001_initial_schema, 0002_demo_rate_limit_buckets)
    ├── config/
    │   ├── provider_catalog.json    # 9 providers, capability flags, privacy notices, routing defaults
    │   └── pricing_catalog.json     # Externalized per-1M token and per-page cost estimates
    ├── scripts/
    │   └── verify_catalog.py        # Offline + optional live catalog verification CLI
    ├── seed/
    │   ├── demo_corpus/             # 4 static PDFs, 2 PNGs, corpus_manifest.json, starter_prompts_cache.json
    │   ├── demo_golden_dataset.json # 36 golden eval cases + 2 static pre-P18 baseline/candidate runs
    │   └── seed_demo.py             # Idempotent zero-AI Demo corpus seed CLI
    ├── src/provena/
    │   ├── main.py                  # App factory, lifespan, CORS, request-ID middleware, semaphores
    │   ├── api/v1/                  # health, auth, demo, workspaces, documents, providers
    │   ├── auth/                    # Dual-mode session service, CSRF, IP extraction, Turnstile
    │   ├── core/                    # Config, error envelope, redacting logger, SSRF HTTP, Argon2/HMAC
    │   ├── db/                      # DSN sanitizer, pool/iterative-scan helpers, 27 ORM models
    │   ├── demo/                    # 7-layer DemoGuard, sliding-window rate limiters, sample cloner
    │   ├── ingestion/               # Upload validation, magic bytes, streaming temp file, PDF probe
    │   ├── providers/               # Catalog loader, BYOK envelope crypto, ModelRouter, 6 adapters
    │   └── storage/                 # ObjectStorage ABC, LocalObjectStorage, S3ObjectStorage
    └── tests/
        ├── unit/                    # 24 unit test modules (no DB or network required)
        └── integration/             # 6 live PostgreSQL/pgvector integration test modules
```

---

## Quick Start (Verified Local Backend)

> **Note:** Only the backend API (`P00`–`P10`) is runnable today. `frontend/` is currently a Next.js 16 scaffold; screens are scheduled for `P20`–`P29`.

### Prerequisites
- Docker Desktop (for `pgvector/pgvector:0.8.7-pg17`)
- [`uv`](https://docs.astral.sh/uv/) (Python 3.12 interpreter is pinned via `backend/.python-version`)

### 1. Create local env file & start PostgreSQL

Copy `.env.docker.example` to `.env.docker` (gitignored) and replace every `CHANGE_ME_*` value. Generate strong secrets with Python inside `backend/`:

```bash
cd backend
uv sync
uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
uv run python -c "import base64, secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"
```

From the repository root, start only PostgreSQL (leave `POSTGRES_PORT=5432` or override it if port `5432` is already in use):

```bash
cp .env.docker.example .env.docker
docker compose --env-file .env.docker up -d --wait postgres
```

### 2. Migrate, seed the static Demo corpus, and launch FastAPI

Because `Settings` uses `env_file=None` (reads strictly from process environment variables), export local host settings when running Alembic, seeding, or Uvicorn directly from `backend/` — note the DB host is `127.0.0.1` on the host machine (Docker Compose uses the `postgres` service hostname internally).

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

Verify the running backend:
- `GET http://127.0.0.1:8000/api/v1/health` — DB-free liveness probe (`{"status": "ok", ...}`).
- `GET http://127.0.0.1:8000/api/v1/ready` — verifies DB connectivity, `pgvector` version, partial HNSW indexes, and storage round-trip.
- `GET http://127.0.0.1:8000/api/v1/demo` — returns the seeded 4-document Demo workspace and 3 cached starter prompts (`live_ai_calls=0`).

Stop PostgreSQL cleanly with `docker compose --env-file .env.docker down` (add `-v` only when intentionally wiping local database state).

---

## Verification & Quality Gates

Run inside `backend/` (integration tests read `DATABASE_URL_DIRECT` or `TEST_DATABASE_URL_DIRECT` and skip automatically if unset):

```bash
uv run pytest tests/unit tests/integration -v
uv run ruff check src tests seed alembic
uv run ruff format --check src tests seed alembic
uv run mypy src/provena
uv run alembic check
uv run python scripts/verify_catalog.py
```

Current verified baseline (against `pgvector/pgvector:0.8.7-pg17`):
- **Tests:** `350 passed, 1 skipped` (only skip: Windows unprivileged symlink test in `tests/unit/test_storage_local.py`).
- **Type Check:** `mypy --strict` passed across `57` source files in `src/provena`.
- **Lint & Format:** `ruff check` (`select = ["ALL"]`) and `ruff format --check` clean across `96` files (`src`, `tests`, `seed`, `alembic`).
- **Schema:** Alembic head `0002_demo_rate_limit_buckets` (`27` app tables, `alembic check` clean, reversible `upgrade -> downgrade base -> upgrade head`).

---

## API Contract & Documentation

- **[docs/master-api-contract.md](docs/master-api-contract.md)** — Frozen 66-endpoint REST specification, dual-mode upload & auth contracts, JSON URL-minting rules (zero `302` redirects), and the canonical `[[cN]]` inline citation wire rule (`§8.1`).
- **[contracts/sse-events.schema.json](contracts/sse-events.schema.json)** — Draft 2020-12 JSON Schema for chat (`meta`, `status`, `trace_step`, `token`, `citation`, `failover_toast`, `done`, `error`) and ingestion (`doc_status`, `page_progress`, `heartbeat`) SSE events.
- **[contracts/openapi.snapshot.json](contracts/openapi.snapshot.json)** — Currently a `0.0.0-placeholder` file; scheduled to be overwritten deterministically from FastAPI in `P19`.
- **[.env.docker.example](.env.docker.example)** & **[.env.cloud.example](.env.cloud.example)** — Full environment contract templates for local Docker vs cloud (`Neon` + `S3` + `Render` + `Vercel`) deployment.

**Currently live `/api/v1` surface (`29` of `66` contract routes):**
- **Health (`2`):** `GET /health`, `GET /ready`
- **Auth (`5`):** `POST /auth/session`, `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`
- **Demo (`1`):** `GET /demo`
- **Workspaces (`5`):** `GET /workspaces`, `POST /workspaces`, `PATCH /workspaces/{workspace_id}`, `DELETE /workspaces/{workspace_id}`, `POST /workspaces/{workspace_id}/load-sample`
- **Documents (`8`):** `GET /workspaces/{workspace_id}/documents`, `POST .../preflight`, `POST .../upload-url`, `POST .../commit-upload`, `POST .../upload`, `PATCH /documents/{document_id}`, `DELETE /documents/{document_id}`, `POST .../bulk`
- **Providers & BYOK (`8`):** `GET /providers/catalog`, `GET /providers/settings`, `PUT /providers/{provider_id}/credential`, `DELETE /providers/{provider_id}/credential`, `POST /providers/{provider_id}/test`, `PUT /providers/routing`, `PUT /providers/fallback-order`, `GET /providers/usage`

The remaining `37` routes (internal wakeup, workspace/document re-index & queue controls, ingestion SSE, Document Inspector & signed streaming, Chat Workbench & export, and Evaluation Harness) are planned across `P13`–`P18`.
