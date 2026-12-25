# Provena — Env-Only Cloud Deployment Runbook (Neon + Render + Vercel)

Switch Provena from **Local Docker** to the **cardless `$0` cloud profile** purely via environment variables — **zero application source-code changes** between environments. For Render Blueprint (`sync: false`) field-by-field onboarding, see the companion guide [render-deployment.md](render-deployment.md).

> **Zero secrets policy:** Never commit `.env.docker`, `.env.cloud`, `backend/.env.render`, or `frontend/.env.vercel`. Never place backend secrets, DSNs, `SYSTEM_*` keys, or `BYOK_*` keys inside Vercel.

---

## 1. Dual-Environment Cutover Matrix

Full templates live in [../.env.docker.example](../.env.docker.example) (`90` keys) and [../.env.cloud.example](../.env.cloud.example) (`86` keys). Backend `Settings` defines **80** validated variables.

| Concern | Local Docker (`.env.docker`) | Cloud `$0` Profile (`.env.cloud`) | Why It Changes |
| :--- | :--- | :--- | :--- |
| `APP_ENV` | `development` | `production` | Enables strict HTTPS/CORS/cookie invariants |
| `DATABASE_URL` | `postgresql+asyncpg://...@postgres:5432/provena` | Neon **`-pooler`** DSN | Transaction-pooled runtime connections |
| `DATABASE_URL_DIRECT` | Same as `DATABASE_URL` | Neon **direct** (unpooled) DSN | Alembic migrations, DDL, and maintenance CLIs only |
| `DB_POOL_MODE` | `direct` (`QueuePool`) | `pgbouncer` (`NullPool`) | Prevents dead sockets across Neon's 5-min scale-to-zero |
| `DB_SSL_MODE` | `disable` | `require` | Strips `sslmode`/`channel_binding`, injects TLS `SSLContext` |
| `STORAGE_BACKEND` | `local` (`/data/storage`) | `s3` | Switches `LocalObjectStorage` → `S3ObjectStorage` |
| `S3_ADDRESSING_STYLE` | (unused) | `path` | Required `forcePathStyle` for Neon regional endpoints / S3 clones |
| `UPLOAD_STRATEGY` | `direct_backend` | `presigned_s3` | Bypasses Vercel Hobby's **4.5 MB** serverless body limit |
| `AUTH_TRANSPORT` | `cookie` | `bearer` *(or `cookie` on custom domain — §7)* | `*.vercel.app` ↔ `*.onrender.com` are cross-site PSL suffixes |
| `COOKIE_SECURE` | `false` | `true` | Mandatory TLS in production |
| `TRUSTED_PROXY_COUNT` | `0` | `1` | Safe client IP extraction behind Render's proxy hop |
| `ARGON2_MEMORY_COST_KIB` / `TIME` / `PARALLELISM` | `65536` / `3` / `4` | `19456` / `2` / `1` | Safe inside Render Free's **512 MB RAM** behind `Semaphore(1)` |
| `JOB_RUNNER_MODE` / `WEB_CONCURRENCY` | `inprocess_db` / `1` | `inprocess_db` / `1` | Event-driven idle-zero-polling; boot guard rejects `> 1` |
| `TURNSTILE_MODE` | `off` | `optional` *(after keys are set)* | Protects uncached custom Demo queries only |
| `PUBLIC_FRONTEND_ORIGIN` | `http://localhost:3000` | `https://<app>.vercel.app` | Exact CORS allow-list origin (never `*`) |

---

## 2. Neon Free Postgres (`DATABASE_URL` vs `DATABASE_URL_DIRECT` & `extversion` Parity)

1. **Provisioning:** Create a Neon Free project in a region matching Render (`aws-ap-southeast-1` matches `region: singapore` in [../render.yaml](../render.yaml)). Select **PostgreSQL 17** if exact major-version parity with Docker (`pgvector/pgvector:0.8.7-pg17`) is desired; Neon defaults new projects to **PostgreSQL 18** *(live staging currently runs `PG18.7`, which is verified compatible)*.
2. **Dual DSNs:**
   - `DATABASE_URL` → Neon **`-pooler`** hostname (`postgresql+asyncpg://...`). Runtime uses `NullPool`, `statement_cache_size=0`, `prepared_statement_cache_size=0`, and UUID-based prepared statement names so transaction pooling never collides.
   - `DATABASE_URL_DIRECT` → Neon **unpooled** hostname (`postgresql+asyncpg://...`). Used strictly by Alembic, `seed_demo.py`, `provena.auth.retention`, and KEK rotation.
   - **DSN Sanitization:** Copy-paste Neon DSNs include `?sslmode=require&channel_binding=require`. Provena's normalizer (`backend/src/provena/db/dsn.py`) strips both params automatically and passes `ssl.create_default_context()` via `connect_args` when `DB_SSL_MODE=require`.
3. **Verify Extension Parity (`extversion`):**
   ```sql
   SELECT version();
   SELECT extname, extversion
   FROM pg_extension
   WHERE extname IN ('vector', 'pg_trgm', 'citext')
   ORDER BY extname;
   ```
   | Extension | Local Docker (`PG17`) | Live Neon Staging (`PG18.7`) | Notes |
   | :--- | :--- | :--- | :--- |
   | `vector` | `0.8.7` | `0.8.7` | Exact match required for `halfvec` + HNSW iterative scan |
   | `pg_trgm` | `1.6` | `1.6` | Exact alphanumeric code lookup (`BRPD-14`, `ERR_409_IDEMPOTENCY`) |
   | `citext` | `1.6` | `1.8` | Expected PG18 minor bump |
4. **Scale-to-Zero Behavior:** Under `JOB_RUNNER_MODE=inprocess_db`, the background job loop awaits an in-process `asyncio.Event` with **zero DB pings** when the queue is empty, allowing Neon to suspend cleanly after ~5 minutes idle. Vector searches set `SET LOCAL hnsw.iterative_scan = 'relaxed_order'` and `SET LOCAL hnsw.max_scan_tuples = 20000` inside each transaction so PgBouncer never leaks session state.

---

## 3. Object Storage S3 (`addressing_style='path'`, CORS & Provider Compatibility)

Create a **private** bucket and set `STORAGE_BACKEND=s3`, `S3_ADDRESSING_STYLE=path` (`forcePathStyle`), and `UPLOAD_STRATEGY=presigned_s3`.

### Required Bucket CORS Policy
Replace `https://YOUR-APP.vercel.app` with your exact Vercel origin (do **not** use `*` in hardened production):

```json
[
  {
    "AllowedOrigins": ["https://YOUR-APP.vercel.app"],
    "AllowedMethods": ["GET", "HEAD", "PUT"],
    "AllowedHeaders": ["Content-Type", "Content-Disposition", "Range"],
    "ExposeHeaders": ["ETag", "Accept-Ranges", "Content-Length", "Content-Range"],
    "MaxAgeSeconds": 3600
  }
]
```

### Safe Headers & S3-Compatible Quirks
- Presigned `PUT` URLs include safe `Content-Type` and `Content-Disposition` headers signed at `POST /documents/upload-url`, and downloads use `ResponseContentDisposition` plus a frontend `fetch` + Blob fallback for named downloads.
- **Neon Object Storage (cardless 5 GB primary target):** Uses regional path-style endpoints (`S3_ADDRESSING_STYLE=path`). Confirm on your branch whether `response-*` query overrides are honored; `PUT`-time headers + Blob fallback work universally.
- **Supabase Storage S3 (active staging backend, cardless S3 alternative):** Two quirks are handled defensively in code (landed in `3ce7a4e`):
  1. [../backend/src/provena/api/v1/documents.py](../backend/src/provena/api/v1/documents.py) (`_verify_stored_object_headers`) logs a warning and tolerates omitted `Content-Disposition` on `head_object` while still strictly enforcing `Content-Type`, byte size, SHA-256, and magic bytes.
  2. [../backend/src/provena/storage/s3.py](../backend/src/provena/storage/s3.py) (`_delete_batch_sync`) automatically falls back from batch `delete_objects()` to bounded single-object `delete_object()` calls when a backend returns `InvalidRequest` / `MalformedXML` / `NotImplemented` (or Supabase's `"required property 'Body'"`).
  - *Hardening note:* Scope Supabase S3 bucket CORS strictly to `PUBLIC_FRONTEND_ORIGIN` rather than `*` when moving past staging.

---

## 4. Render Free Backend (`backend/`)

Render Free provides **512 MB RAM**, **0.1 vCPU** (Docker memtest verifies `512m` / `0.25 vCPU`), **750 instance-hrs/mo**, sleeps after **15 min idle**, and has **no SSH shell**. Use [../render.yaml](../render.yaml) (`plan: free`, `region: singapore`).

- **Single Worker Lock:** `backend/Dockerfile` pins `uvicorn provena.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1`. `PORT` is intentionally omitted from `render.yaml` so Render's runtime-injected `PORT` applies. Startup fails fast if `WEB_CONCURRENCY > 1` with `JOB_RUNNER_MODE=inprocess_db`.
- **Health Check Target (Critical):** Point Render's health check **strictly to DB-free `GET /api/v1/health`** (`5s` timeout) — **never** `/api/v1/ready`, which queries Postgres and would block Neon from scaling to zero.
- **512 MB RAM Safety:** `MAX_CONCURRENT_INGEST_JOBS=1`, `PDF_ISOLATION_MODE=subprocess`, `EXPORT_PDF_TIMEOUT_SECONDS=60`, `ARGON2_MEMORY_COST_KIB=19456` / `ARGON2_TIME_COST=2` / `ARGON2_PARALLELISM=1`, and a shared heavy-task `Semaphore(1)` held strictly around CPU/subprocess windows (never across Vision HTTP calls or pacing sleeps).
- **Cold-Start UX:** First request after idle sleep takes ~28–60s (live staging measured `27.7s` cold → `328–640 ms` warm). The frontend surfaces a non-blocking waking-up hint while bootstrapping.
- **Optional Wakeup Hook:** Set a 32B+ CSPRNG `INTERNAL_WAKEUP_TOKEN` to enable `POST /api/v1/internal/wakeup` with header `X-Internal-Wakeup-Token` (constant-time `hmac.compare_digest`; sweeps expired job leases and sets the in-process `asyncio.Event`). Leaving it blank keeps the route **fail-closed (`503`)**.

### Remote Migration, Demo Seed & Retention (No SSH Shell)
Load your local gitignored `backend/.env.render` into the current shell session without printing secrets:

**Windows PowerShell 5.1:**
```powershell
Set-Location backend
Get-Content .env.render | ForEach-Object {
    $line = $_.Trim()
    if (-not $line -or $line.StartsWith('#') -or -not $line.Contains('=')) { return }
    $k, $v = $line.Split('=', 2)
    $v = $v.Trim()
    if ($v.Length -ge 2 -and $v[0] -eq $v[-1] -and ($v[0] -eq "'" -or $v[0] -eq '"')) {
        $v = $v.Substring(1, $v.Length - 2)
    }
    [Environment]::SetEnvironmentVariable($k.Trim(), $v, 'Process')
}
uv run --frozen alembic upgrade head
uv run --frozen python seed/seed_demo.py
uv run --frozen python scripts/verify_catalog.py --strict --timeout 20
```

**macOS / Linux (Bash):**
```bash
cd backend
set -a && source .env.render && set +a
uv run --frozen alembic upgrade head
uv run --frozen python seed/seed_demo.py
uv run --frozen python scripts/verify_catalog.py --strict --timeout 20
```

Run periodic expired anonymous session cleanup (deletes storage prefixes **strictly before** DB rows):
```bash
uv run --frozen python -m provena.auth.retention --dry-run --prune-expired-demo-buckets
uv run --frozen python -m provena.auth.retention --prune-expired-demo-buckets
```

---

## 5. Vercel Hobby Frontend (`frontend/`)

- **Build Output:** [../frontend/next.config.ts](../frontend/next.config.ts) sets `output: process.env.VERCEL ? undefined : "standalone"`, so Vercel deploys natively while Docker keeps standalone output. *(Note: `frontend/package.json` pins `engines.node = "24.x"`; live Vercel runtime currently reports `26.x` — monitor dependency/build parity on upgrades.)*
- **Strictly 6 Public Variables in Vercel (Zero Backend Secrets):**
  ```text
  NEXT_PUBLIC_API_BASE_URL=https://YOUR-API.onrender.com
  NEXT_PUBLIC_AUTH_TRANSPORT=bearer
  NEXT_PUBLIC_UPLOAD_STRATEGY=presigned_s3
  NEXT_PUBLIC_S3_ORIGIN=https://YOUR-S3-ENDPOINT-ORIGIN
  NEXT_PUBLIC_TURNSTILE_MODE=optional
  NEXT_PUBLIC_TURNSTILE_SITE_KEY=<your-site-key>
  ```
- **Bypassing the 4.5 MB Upload Cap:** `UPLOAD_STRATEGY=presigned_s3` sends file bytes straight from the browser to S3 via presigned `PUT` (live staging verified a `49 MiB` / `51,380,152`-byte direct upload completing in `6.4s` with zero traffic through Vercel).
- **Strict Nonce CSP (`frontend/src/proxy.ts`):** Generates a per-request `x-nonce` forwarding Render (`NEXT_PUBLIC_API_BASE_URL`), S3 (`NEXT_PUBLIC_S3_ORIGIN`), `'wasm-unsafe-eval'`, `worker-src 'self' blob:`, and `https://challenges.cloudflare.com`. `NEXT_PUBLIC_S3_ORIGIN` must match the S3 endpoint origin (scheme + host, no bucket path).

---

## 6. Optional Cloudflare Turnstile (`TURNSTILE_MODE=optional`)

- Leave `TURNSTILE_MODE=off` during local Docker development and initial staging bring-up.
- **Populate BOTH `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY` in Render (and `NEXT_PUBLIC_TURNSTILE_SITE_KEY` + `NEXT_PUBLIC_TURNSTILE_MODE=optional` in Vercel) *before* switching Render to `TURNSTILE_MODE=optional`.**
- Turnstile runs **strictly on uncached custom Demo queries** — it never blocks cached starter prompts or authenticated BYOK requests, and fails closed (`403 TURNSTILE_REQUIRED` / `403 TURNSTILE_FAILED`) when misconfigured or rejected.

---

## 7. Stricter Same-Site Custom-Domain Profile (`AUTH_TRANSPORT=cookie`)

If you attach a custom domain with same-site subdomains (for example `https://app.example.com` and `https://api.example.com`), switch from `bearer` (`localStorage`) to `HttpOnly; SameSite=Lax; Secure` cookies purely via env vars:

| Service | Env Variable | New Value |
| :--- | :--- | :--- |
| Render (`backend/`) | `PUBLIC_FRONTEND_ORIGIN` | `https://app.example.com` |
| Render (`backend/`) | `PUBLIC_BACKEND_ORIGIN` | `https://api.example.com` |
| Render (`backend/`) | `AUTH_TRANSPORT` | `cookie` |
| Render (`backend/`) | `COOKIE_DOMAIN` | `.example.com` |
| Render (`backend/`) | `COOKIE_SECURE` | `true` |
| Vercel (`frontend/`) | `NEXT_PUBLIC_API_BASE_URL` | `https://api.example.com` |
| Vercel (`frontend/`) | `NEXT_PUBLIC_AUTH_TRANSPORT` | `cookie` |
| S3 Bucket CORS | `AllowedOrigins` | `["https://app.example.com"]` |

**Important:** Trigger a **fresh Vercel production build** after changing `NEXT_PUBLIC_AUTH_TRANSPORT` so the client bundle bakes `"cookie"` instead of `"bearer"`.

---

## 8. Pure `S3_*` Env-Var Swap for Cloudflare R2

If shared project egress on Neon Object Storage exceeds `5 GB/mo`, switch to **Cloudflare R2** (`10 GB` free, `$0` egress; card required on Cloudflare) by swapping **only** these variables — **zero code changes**:

| Service | Variable | Cloudflare R2 Value |
| :--- | :--- | :--- |
| Render | `S3_ENDPOINT_URL` | `https://<CLOUDFLARE_ACCOUNT_ID>.r2.cloudflarestorage.com` |
| Render | `S3_BUCKET` | `<your-r2-bucket>` |
| Render | `S3_REGION` | `auto` |
| Render | `S3_ACCESS_KEY_ID` | `<r2-access-key-id>` |
| Render | `S3_SECRET_ACCESS_KEY` | `<r2-secret-access-key>` |
| Render | `S3_ADDRESSING_STYLE` | `path` |
| Vercel | `NEXT_PUBLIC_S3_ORIGIN` | `https://<CLOUDFLARE_ACCOUNT_ID>.r2.cloudflarestorage.com` |

After swapping: apply the §3 CORS policy to the R2 bucket, redeploy Render + rebuild Vercel, re-run `uv run --frozen python seed/seed_demo.py` to copy the canonical Demo PDFs/PNGs into R2, and verify `GET /api/v1/ready` reports `storage_ok: true`.

---

## 9. Post-Cutover Smoke Checklist & Rollback

1. `GET /api/v1/health` → `200` (`status: "ok"`, `job_runner_mode: "inprocess_db"`, DB-free).
2. `GET /api/v1/ready` → `200` (`db_ok: true`, `pgvector_extversion: "0.8.7"`, `storage_ok: true`, `missing_hnsw_indexes: []`).
3. `OPTIONS /api/v1/documents/.../original` with `Origin: $PUBLIC_FRONTEND_ORIGIN` and `Access-Control-Request-Headers: Range` → `200`, exact `Access-Control-Allow-Origin`, `Range` allowed, evil origin rejected (`400`).
4. `uv run --frozen python scripts/verify_catalog.py --strict --timeout 20` → `exit=0`.
5. Live Demo starter (`multi_doc_conflict`) → `200` SSE, `is_cached_demo: true`, `$0.00`.
6. Live presigned upload → `PUT 200` → `commit-upload 202` → `ready` → `DELETE /workspaces/{id} 200` (confirm S3 prefix empty).
7. Live uncached Flows 3 & 4 → accurate figures + persisted `[[cN]]` citations (`citation_count >= 1`).
8. **Rollback:** Revert Render/Vercel deployment to the previous healthy commit or restore prior `S3_*` / `AUTH_TRANSPORT` env vars (if reverting `AUTH_TRANSPORT`, rebuild Vercel immediately). For DB schema rollbacks, run `uv run --frozen alembic downgrade <rev>` strictly on `DATABASE_URL_DIRECT`.
