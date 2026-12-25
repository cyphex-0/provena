# Provena Backend — Render Production Deployment Runbook

Deploy the Provena backend (`g:\programming\provena`, repo `https://github.com/cyphex-0/provena`) as a **Render Free (512 MB RAM) Docker Web Service** paired with **Neon Postgres 17 (`pgvector:0.8.7`)**, **S3-compatible object storage**, and a cross-origin **Vercel** frontend (`AUTH_TRANSPORT=bearer`).

> **Zero secrets policy:** Never commit real values to Git, never paste backend secrets into Vercel, and never echo `.env.docker`, `backend/.env.render`, or `frontend/.env.vercel` contents in logs or CI output.

---

## 1. Generate Production CSPRNG Secrets Locally

Run from Windows PowerShell 5.1 inside `g:\programming\provena\backend` (copy output straight into a password manager and Render Dashboard — never commit it):

```powershell
Set-Location g:\programming\provena\backend
uv run python -c "import base64, json, secrets; print('BYOK_KEK_KEYS=' + json.dumps({'v1': base64.b64encode(secrets.token_bytes(32)).decode()})); print('BYOK_FINGERPRINT_KEY=' + secrets.token_urlsafe(32)); print('INTERNAL_WAKEUP_TOKEN=' + secrets.token_urlsafe(32))"
```

Keep `BYOK_KEK_KEYS` formatted as valid single-line JSON (`{"v1":"<base64-32-bytes>"}`) matching `BYOK_ACTIVE_KEK_VERSION=v1`.

---

## 2. Provision External Services

### A. Neon Postgres 17 (`pgvector:0.8.7`)
1. Create a Neon project on **PostgreSQL 17** in **Singapore (`aws-ap-southeast-1`)** to match `region: singapore` in [render.yaml](file:///g:/programming/provena/render.yaml).
2. Copy **both** connection strings (DSN sanitizer strips `sslmode` / `channel_binding` and enables TLS automatically under `DB_SSL_MODE=require`):
   - `DATABASE_URL`: **pooled** (`-pooler`) host, using scheme `postgresql+asyncpg://...`
   - `DATABASE_URL_DIRECT`: **direct** (unpooled) host, using scheme `postgresql+asyncpg://...` (used strictly by Alembic migrations and DDL)
3. Verify `pgvector` reports `0.8.7` via `/api/v1/ready` after migration (Step 4).

### B. S3-Compatible Object Storage + CORS Rule
Create a **private** bucket (e.g., `provena-prod`). Because [render.yaml](file:///g:/programming/provena/render.yaml) sets `S3_ADDRESSING_STYLE="path"` and `UPLOAD_STRATEGY="presigned_s3"`, browser uploads go directly to S3 and PDF previews use HTTP `Range` requests.

> **Card-free S3 options:** `S3_ADDRESSING_STYLE=path` works cleanly with **Neon Object Storage**, **Cloudflare R2**, and card-free S3-compatible alternatives such as **Supabase Storage S3** or **Backblaze B2** (set `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_REGION`, `S3_ACCESS_KEY_ID`, and `S3_SECRET_ACCESS_KEY` to match your chosen provider; for R2 use `S3_REGION=auto`).

Apply this CORS policy to your bucket (replace `https://YOUR-APP.vercel.app` with your exact Vercel production origin):

```json
[
  {
    "AllowedOrigins": ["https://YOUR-APP.vercel.app"],
    "AllowedMethods": ["PUT", "GET", "HEAD"],
    "AllowedHeaders": ["Content-Type", "Content-Disposition", "Range"],
    "ExposeHeaders": ["ETag", "Accept-Ranges", "Content-Length", "Content-Range"],
    "MaxAgeSeconds": 3600
  }
]
```

### C. `$0` Free-Tier AI System Keys
Create free-tier API keys for the providers wired into `backend/config/provider_catalog.json`:
- **Required for `default_routing` & `verify_catalog.py --strict`:** Google AI Studio (`SYSTEM_GEMINI_API_KEY`), OpenRouter (`SYSTEM_OPENROUTER_API_KEY`), Cloudflare Workers AI (`SYSTEM_CF_ACCOUNT_ID`, `SYSTEM_CF_API_TOKEN`).
- **Recommended fallback pool:** Groq (`SYSTEM_GROQ_API_KEY`).
- **Optional trial providers:** Jina (`SYSTEM_JINA_API_KEY`), Cohere (`SYSTEM_COHERE_API_KEY`).

---

## 3. Deploy via Render Blueprint (`render.yaml`)

1. Push your reviewed commits to `main` on `https://github.com/cyphex-0/provena`.
2. In **Render Dashboard → New → Blueprint**, connect `cyphex-0/provena` (`branch: main`). Render reads repo-root [render.yaml](file:///g:/programming/provena/render.yaml):
   - `runtime: docker`, `plan: free` (512 MB RAM, `WEB_CONCURRENCY=1`, `MAX_CONCURRENT_INGEST_JOBS=1`, `ARGON2_MEMORY_COST_KIB=19456`, `PDF_ISOLATION_MODE=subprocess`)
   - `region: singapore` (immutable after creation — align with Neon's region)
   - `dockerfilePath: ./backend/Dockerfile`, `dockerContext: ./backend`
   - `healthCheckPath: /api/v1/health` (strictly DB-free; zero idle Neon wake-ups)
   - `autoDeployTrigger: commit` with `buildFilter` scoped to `backend/**`, `contracts/**`, and `render.yaml`
   - **Dynamic `$PORT`:** `PORT` is intentionally omitted from `render.yaml` `envVars` so Render's runtime-injected `PORT` (typically `10000`) overrides the image default `8000`.
3. Fill in the **24 `sync: false` keys** in the Render Blueprint form:

### (a) Required for first live deploy (17 keys)

| Key | Value / Notes |
| :--- | :--- |
| `PUBLIC_FRONTEND_ORIGIN` | Exact Vercel origin (e.g., `https://your-app.vercel.app`), never `*` |
| `PUBLIC_BACKEND_ORIGIN` | Exact Render origin (e.g., `https://provena-api.onrender.com`) |
| `DATABASE_URL` | Neon pooled (`-pooler`) `postgresql+asyncpg://...` DSN |
| `DATABASE_URL_DIRECT` | Neon direct (unpooled) `postgresql+asyncpg://...` DSN |
| `S3_ENDPOINT_URL` | S3-compatible endpoint URL (HTTPS) |
| `S3_BUCKET` | Private bucket name |
| `S3_REGION` | Bucket region (e.g., `ap-southeast-1`, or `auto` for R2) |
| `S3_ACCESS_KEY_ID` | S3 access key ID |
| `S3_SECRET_ACCESS_KEY` | S3 secret access key |
| `BYOK_KEK_KEYS` | Single-line JSON `{"v1":"<base64-32-bytes>"}` from Step 1 |
| `BYOK_FINGERPRINT_KEY` | 32B+ CSPRNG secret from Step 1 |
| `TURNSTILE_MODE` | Set `off` for initial staging bring-up; switch to `optional` only **after** setting Turnstile keys |
| `SYSTEM_GEMINI_API_KEY` | Google AI Studio free-tier key (`default_routing`: vision/router/synthesizer) |
| `SYSTEM_OPENROUTER_API_KEY` | OpenRouter free-tier key (`default_routing`: eval_judge + fallbacks) |
| `SYSTEM_GROQ_API_KEY` | Groq free-tier key (fast/LLM/vision fallback resilience) |
| `SYSTEM_CF_ACCOUNT_ID` | Cloudflare account ID (`default_routing`: embedding) |
| `SYSTEM_CF_API_TOKEN` | Cloudflare Workers AI token (`default_routing`: embedding) |

### (b) Optional / safe to leave blank on initial Blueprint apply (7 keys)

| Key | Behavior When Blank |
| :--- | :--- |
| `ASSET_URL_SIGNING_KEY` | Unused when `STORAGE_BACKEND=s3` (normalized to `None`) |
| `REDIS_URL` | Uses Postgres `demo_rate_limit_buckets` sliding-window counters |
| `INTERNAL_WAKEUP_TOKEN` | Keeps `POST /api/v1/internal/wakeup` disabled (fail-closed `503`) |
| `TURNSTILE_SITE_KEY` | Unused while `TURNSTILE_MODE=off`; set before switching to `optional` |
| `TURNSTILE_SECRET_KEY` | Unused while `TURNSTILE_MODE=off`; **must** be set before `TURNSTILE_MODE=optional` (otherwise uncached Demo queries fail closed) |
| `SYSTEM_JINA_API_KEY` | Optional Jina trial key skipped |
| `SYSTEM_COHERE_API_KEY` | Optional Cohere trial key skipped |

> **Turnstile hardening:** `Settings` permits `TURNSTILE_MODE=optional` without validating key presence at boot, while `TurnstileVerifier` fails closed at runtime on uncached Demo queries if `TURNSTILE_SECRET_KEY` is blank. Always populate both Turnstile keys in Render Dashboard **before** changing `TURNSTILE_MODE` from `off` to `optional`.

---

## 4. Remote Schema Migration, Demo Seeding & Catalog Check

Render Free has **no SSH shell**. Run migrations, idempotent seeding, and catalog verification from your local machine (or CI) using your local gitignored `backend/.env.render` containing all 80 vars.

> **`seed_demo.py` safety guard:** `seed_demo.py` refuses to fall back to `LocalObjectStorage` when `STORAGE_BACKEND=s3` and full `Settings` env vars are missing. Load **all** vars from `backend/.env.render` into the current PowerShell process before running the commands below.

```powershell
Set-Location g:\programming\provena\backend

# Load backend/.env.render into this shell session only (never prints values)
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

# 1. Apply Alembic schema strictly over DATABASE_URL_DIRECT (NullPool + TLS)
uv run alembic upgrade head; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 2. Seed canonical Demo Corpus & Golden Eval dataset idempotently ($0 / 0 AI calls)
uv run python seed/seed_demo.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 3. Verify catalog offline + live /models reachability for all default_routing providers
uv run python scripts/verify_catalog.py --strict
```

---

## 5. Post-Deploy Live Smoke Checklist

Set `$api` and `$origin` to your live Render and Vercel URLs in PowerShell 5.1:

```powershell
$api = "https://YOUR-API.onrender.com"
$origin = "https://YOUR-APP.vercel.app"

# 1. DB-free liveness (HTTP 200, status="ok", job_runner_mode="inprocess_db")
Invoke-RestMethod "$api/api/v1/health"

# 2. Deep readiness (HTTP 200, db_ok=True, pgvector_extversion="0.8.7", storage_ok=True, missing_hnsw_indexes=[])
Invoke-RestMethod "$api/api/v1/ready"

# 3. Cross-origin CORS + Range preflight (expect exact Allow-Origin, NO Allow-Credentials in bearer mode)
$pre = Invoke-WebRequest -Method Options -Uri "$api/api/v1/documents/00000000-0000-0000-0000-000000000001/original" `
    -Headers @{ Origin = $origin; "Access-Control-Request-Method" = "GET"; "Access-Control-Request-Headers" = "Range" }
$pre.StatusCode
$pre.Headers["Access-Control-Allow-Origin"]
$pre.Headers["Access-Control-Allow-Credentials"]
$pre.Headers["Access-Control-Allow-Headers"]

# 4. Bearer session bootstrap (expect auth_transport="bearer" and non-empty session_token)
$sess = Invoke-RestMethod -Method Post -Uri "$api/api/v1/auth/session" -Headers @{ Origin = $origin }
$sess.auth_transport
[bool]$sess.session_token

# 5. Demo overview & starter prompts (expect document_count >= 1 and 3 cached starter prompts)
$demo = Invoke-RestMethod "$api/api/v1/demo" -Headers @{ Authorization = "Bearer $($sess.session_token)" }
$demo.document_count
$demo.starter_prompts.Count
```

*(Optional)* If `INTERNAL_WAKEUP_TOKEN` is configured, trigger stale-lease recovery after an unexpected cold restart:
```powershell
Invoke-RestMethod -Method Post -Uri "$api/api/v1/internal/wakeup" `
    -Headers @{ "X-Internal-Wakeup-Token" = $env:INTERNAL_WAKEUP_TOKEN }
```

---

## 6. Periodic Retention Maintenance (Manual or Scheduled CI)

Because Render Free has no cron/SSH shell and Provena uses zero idle background polling, run retention cleanup periodically from a trusted machine or scheduled GitHub Action with full `backend/.env.render` env loaded:

```powershell
# Preview eligible expired anonymous sessions & expired Demo buckets without deleting
uv run python -m provena.auth.retention --dry-run --prune-expired-demo-buckets

# Delete S3 prefixes first, then expired DB rows (never touches canonical Demo or registered users)
uv run python -m provena.auth.retention --prune-expired-demo-buckets
```
