# Provena — Master REST & Streaming API Contract (`/api/v1`)

> **Status:** Frozen Foundation Contract (`Phase P03` · `[FOUNDATION]`)  
> **Architecture Source of Truth:** [implementation.md](file:///g:/programming/provena/implementation.md) (`§4.1`, `§4.2`, `§4.3`, `§5`, `§6`, `§7`)  
> **Product Source of Truth:** [provena_complete_product_requirements_document_prd.md](file:///g:/programming/provena/provena_complete_product_requirements_document_prd.md) (`§4`, `§5`, `§6`, `§7`, `§8`)  
> **Machine-Readable SSE Schema:** [sse-events.schema.json](file:///g:/programming/provena/contracts/sse-events.schema.json) (JSON Schema Draft 2020-12)  
> **OpenAPI Snapshot Lifecycle:** [openapi.snapshot.json](file:///g:/programming/provena/contracts/openapi.snapshot.json) (OpenAPI `3.1.0` placeholder frozen in `P03`, deterministically overwritten in `P19`, consumed in `P21`)

---

## 1. Contract Governance & Track Independence

This document freezes the shared boundary between **Track 1 (`backend/`, Python 3.12 / FastAPI, `P04`–`P19`)** and **Track 2 (`frontend/`, Next.js 16 / TypeScript strict, `P20`–`P29`)**. Zero runtime code is shared between `backend/` and `frontend/`.

### 1.1 Base Wire Conventions
- **API Prefix:** Every REST and SSE route is mounted under `/api/v1`.
- **Content Encoding:** UTF-8 JSON (`application/json`) for REST requests/responses; `text/event-stream; charset=utf-8` for SSE; `multipart/form-data` exclusively for `direct_backend` uploads.
- **Identifiers:** Canonical lowercase hyphenated UUID strings (v4/v7) for all entity IDs (`workspace_id`, `document_id`, `asset_id`, `conversation_id`, `message_id`, `dataset_id`, `case_id`, `run_id`, `result_id`).
- **Timestamps:** UTC ISO-8601 / RFC 3339 strings (`Z` or `+00:00`, stored as Postgres `TIMESTAMPTZ`).
- **Correlation Header:** Every response includes `X-Request-ID` matching `ErrorEnvelope.request_id` on failures.
- **Document Counts:** Zero hardcoded Demo corpus sizes — `document_count`, `ready_document_count`, and `All Documents (N)` always reflect live DB counts (3, 4, or 5+ docs).
- **Secret Hygiene:** Plaintext BYOK API keys, DEKs, KEKs, `ASSET_URL_SIGNING_KEY`, `INTERNAL_WAKEUP_TOKEN`, and upstream authorization headers are **never** returned in responses, logs, Decision Traces, Eval results, or exports.

### 1.2 `contracts/openapi.snapshot.json` Regeneration Workflow
- **`P03` (Current):** Holds a minimal valid OpenAPI `3.1.0` placeholder marked with `"x-provena-snapshot-status": "placeholder"` and `"version": "0.0.0-placeholder"`. Do **not** generate frontend types from the placeholder.
- **`P19` (End of Track 1 — Backend Freeze):** `backend/scripts/export_openapi.py` deterministically exports `create_app().openapi()` (sorted keys, 2-space indent, UTF-8, LF newlines, no placeholder extension) to `contracts/openapi.snapshot.json`. Contract tests assert `export_openapi.py --check` exits `0`.
  ```powershell
  Set-Location 'g:\programming\provena\backend'
  uv run python scripts/export_openapi.py
  uv run python scripts/export_openapi.py --check
  ```
- **`P21` (Track 2 — Frontend Type Generation):**
  ```powershell
  Set-Location 'g:\programming\provena\frontend'
  npx openapi-typescript ../contracts/openapi.snapshot.json -o src/lib/api/generated/schema.d.ts
  ```
  Generated files under `frontend/src/lib/api/generated/` are **never hand-edited**.
- **`P30` (Integration Parity):** Live `http://localhost:8000/openapi.json` is diffed against `contracts/openapi.snapshot.json` to confirm zero drift.

---

## 2. Auth Scopes, Dual Auth Transport & CSRF

### 2.1 Authorization Scope Legend

| Scope Tag | Meaning |
| :--- | :--- |
| `public` | No session required (liveness/readiness probes, session bootstrap, login, public Demo summary, non-sensitive catalog). |
| `session` | Valid authenticated anonymous or registered session required (`cookie` or `bearer`). Allows reading shared `is_demo=true` canonical corpus/eval runs and scoping personal Demo conversations. |
| `owner_only` | Caller must own the target resource (or hold its `workspace_id` / `conversation_id` / `message_id`). Cross-user / cross-session access returns `404 NOT_FOUND` or `403 FORBIDDEN` (zero metadata leak). In the Demo Workspace, conversations, messages, citations, and trace steps are strictly `owner_only` per visitor `session_id` / `user_id`. |
| `demo_blocked` | Rejects mutations targeting the global canonical Demo Workspace (`is_demo=true`) with `403 DEMO_READ_ONLY`. Visitors can save personal BYOK keys scoped to their own session/account (never mutating system keys). |
| `internal_token` | Protected strictly by **`X-Internal-Wakeup-Token`** header matched against `INTERNAL_WAKEUP_TOKEN` using `hmac.compare_digest`. Fails closed with `503` if `INTERNAL_WAKEUP_TOKEN` is unset, and `403 FORBIDDEN` if the header is missing or invalid. Does **not** reuse `Authorization: Bearer`. |
| `signed_url` | `local`-mode only short-lived HMAC-signed query parameters (`?exp=<unix>&sig=<hex>`) verified via `hmac.compare_digest` with dedicated `ASSET_URL_SIGNING_KEY`. Returns `404 NOT_FOUND` when `STORAGE_BACKEND != local` or object is deleted. |

### 2.2 Dual Auth Transport (`AUTH_TRANSPORT` ↔ `NEXT_PUBLIC_AUTH_TRANSPORT`)

| Dimension | `cookie` Mode (Local Docker / Same-Site Custom Domain) | `bearer` Mode (Cross-Origin Free Cloud: `*.vercel.app` ↔ `*.onrender.com`) |
| :--- | :--- | :--- |
| **Credential Carrier** | `HttpOnly; SameSite=Lax; Secure` (HTTPS prod) session cookie. `COOKIE_DOMAIN` blank on localhost, `.<domain>` on custom domain. | `Authorization: Bearer <opaque-session-token>` header. Never placed in URL query strings. |
| **Client Fetch Mode** | `credentials: "include"` | `credentials: "omit"` on API calls (no cross-site cookie dependency). |
| **Browser Persistence** | Managed by browser cookie jar (JS never reads token). | Opaque revocable token stored in **`localStorage`** for **both** anonymous and registered `bearer` sessions so F5 reloads and multi-tab `/documents/[documentId]?page=N` deep-links work seamlessly. **Zero BYOK API keys are ever stored in browser storage.** |
| **Cross-Tab Sync** | Shared automatically by cookie jar. | `window` `storage` event listener syncs logout, account upgrade, and session reset across tabs. |
| **CSRF Defense** | State-changing requests (`POST`, `PUT`, `PATCH`, `DELETE`) enforce exact `Origin` match against `PUBLIC_FRONTEND_ORIGIN`. | Immune to cookie CSRF (explicit `Authorization` header required); CORS still pins exact `PUBLIC_FRONTEND_ORIGIN` (never `*` with credentials). |
| **At-Rest Hashing & Revocation** | Opaque CSPRNG token stored strictly as SHA-256 hash (`user_sessions.session_token_hash`). No refresh-token endpoint. | Identical SHA-256 DB session storage. `POST /api/v1/auth/logout` revokes DB row; on `401 UNAUTHORIZED`, client clears stale token and re-bootstraps anonymous session or prompts re-login. |

---

## 3. Pagination, Filtering & Sorting Conventions

All paginated collection endpoints accept:
- `page`: integer `>= 1` (default `1`).
- `page_size`: integer `1..100` (default `20`).
- `sort`: endpoint-specific allow-listed sort key with deterministic tie-breaker (e.g., `created_at_desc`, `created_at_asc`, `filename_asc`, `page_count_desc`; secondary tie-breaker `id DESC`).

Standard paginated response envelope:
```json
{
  "items": [],
  "total": 42,
  "page": 1,
  "page_size": 20,
  "has_more": true
}
```
Endpoint-specific extensions keep the same top-level pagination keys and add:
- `GET /api/v1/workspaces/{workspace_id}/documents`: adds `facets: { status: {}, doc_type: {}, tags: {} }` (counts scoped to caller's workspace).
- `GET /api/v1/eval/runs/{run_id}`: returns run summary + 5-KPI scorecard alongside `results` (paginated with `total`, `page`, `page_size`, `has_more` when filtering large suites).

---

## 4. Standard Error Envelope & All 24 Machine Error Codes

### 4.1 `ErrorEnvelope` Structure (All Non-2xx Responses)

```json
{
  "code": "DEMO_QUOTA_EXHAUSTED",
  "message": "Daily demo quota has been reached. Try again after reset or add your own API key in Settings.",
  "details": null,
  "request_id": "550e8400-e29b-41d4-a716-446655440000",
  "retry_after_seconds": 3600
}
```

- `code` (`string`, required): One of the 24 exact machine codes in §4.2.
- `message` (`string`, required): Safe, UX-ready copy containing zero secrets, internal paths, SQL text, or Python tracebacks.
- `details` (`object | array | null`, optional): Optional structured field/row validation errors (e.g., CSV import line errors, `matched_document_id` on `VERSION_CONFLICT`, `{ fallback_format: "markdown", reason: "timeout" }` on `EXPORT_PDF_FALLBACK_REQUIRED`).
- `request_id` (`string`, required): Correlation UUID matching the `X-Request-ID` HTTP header.
- `retry_after_seconds` (`integer | null`, optional): Wait hint in seconds; whenever non-null, mirrored verbatim in the HTTP **`Retry-After`** response header.

> **Critical Session-Safety Rule (`PROVIDER_AUTH_FAILED` ≠ `401`):** Backend routes **must never** return HTTP `401` for an upstream AI provider API-key rejection. `PROVIDER_AUTH_FAILED` maps to HTTP **`502`** (and `POST /api/v1/providers/{provider_id}/test` returns `200 { ok: false, latency_ms, error_code, error_message }`), reserving HTTP `401` strictly for Provena session auth failures so `frontend/src/lib/api/client.ts` never wipes a caller's valid `bearer` session token due to a bad BYOK key.

> **Client Branching Rule:** Frontend code must always branch on `error.code` (never solely on raw HTTP status code), because multiple domain errors share statuses like `403`, `409`, `422`, and `429`.

### 4.2 Complete Error Code Registry (24 / 24 Verbatim)

| # | Machine Code | Canonical HTTP Status | Retryable | Trigger Condition & Key Notes |
| :---: | :--- | :---: | :---: | :--- |
| 1 | `VALIDATION_ERROR` | `422` | No | Invalid request schema, empty/punctuation-only prompt (Unicode `\p{L}\|\p{N}` check), malformed CSV/JSON import rows (`details` carries row/field errors), or invalid query/path param / inactive upload strategy mode. |
| 2 | `UNAUTHORIZED` | `401` | No (re-auth) | Missing, expired, or revoked Provena session token/cookie; or expired/missing HMAC signature on `local` signed asset route. |
| 3 | `FORBIDDEN` | `403` | No | Caller lacks ownership/permission, CSRF `Origin` mismatch in `cookie` mode, invalid `X-Internal-Wakeup-Token`, or tampered/replayed HMAC signature on `local` signed asset route. |
| 4 | `DEMO_READ_ONLY` | `403` | No | Any mutation targeting the global canonical Demo Workspace (`is_demo=true`), including uploads, deletes, re-index, tags/`supersedes`, eval dataset mutations, or live eval runs. |
| 5 | `NOT_FOUND` | `404` | No | Resource does not exist, belongs to another owner, was hard-deleted, or `local` signed stream endpoint called when `STORAGE_BACKEND != local`. |
| 6 | `FILE_TOO_LARGE` | `413` | No | Uploaded file exceeds `MAX_UPLOAD_SIZE_MB` (default `50` MB). |
| 7 | `TOO_MANY_FILES` | `400` | No | Upload batch exceeds `MAX_FILES_PER_BATCH` (default `10` files). |
| 8 | `UNSUPPORTED_FILE_TYPE` | `415` | No | Extension or magic bytes outside allow-list (`PDF`, `PNG`, `JPG`, `JPEG`, `WebP`, `MD`, `TXT`, `CSV`). |
| 9 | `ENCRYPTED_OR_CORRUPTED_FILE` | `422` | No | Password-protected, truncated, or corrupted PDF/image failing pre-queue validation probe. Rejected S3 objects are deleted immediately. |
| 10 | `DUPLICATE_SKIPPED` | `409` | No | Exact SHA-256 content match already exists in workspace (`POST /upload` or `/commit-upload`). Skips parsing to save quota. *Note:* `POST /preflight` returns `200` with `status: "duplicate_skip"`. |
| 11 | `VERSION_CONFLICT` | `409` | After user choice | Same filename exists in workspace with different content SHA-256 and no `resolution` supplied (`details.matched_document_id` included). User selects `keep_separate` or `supersede`. *Note:* `POST /preflight` returns `200` with `status: "version_conflict"`. |
| 12 | `WORKSPACE_EMPTY` | `409` | After upload | Chat query submitted to a workspace with `0` ready/searchable documents. Zero AI provider calls are made. |
| 13 | `REINDEX_REQUIRED` | `409` | After re-index | Workspace `embedding_profile_id` differs from active embedding routing config (`workspace.reindex_required=true`). Blocks cross-space vector queries. |
| 14 | `ALL_PROVIDERS_RATE_LIMITED` | `429` | Yes (`Retry-After`) | All eligible primary + fallback providers are rate-limited or cooling down. `retry_after_seconds` reflects earliest `cooldown_until`. |
| 15 | `DEMO_QUOTA_EXHAUSTED` | `429` | Yes (`Retry-After`) | Global daily Demo circuit breaker (`DEMO_GLOBAL_DAILY_QUERIES` or `DEMO_GLOBAL_DAILY_TOKENS`) tripped. `retry_after_seconds` targets next UTC reset window. |
| 16 | `DEMO_RATE_LIMITED` | `429` | Yes (`Retry-After`) | Per-session or per-IP sliding-window Demo limit (or Demo concurrency cap) exceeded. Client IP derived via `TRUSTED_PROXY_COUNT`. |
| 17 | `TURNSTILE_REQUIRED` | `403` | After challenge | `TURNSTILE_MODE=optional` active and an uncached custom Demo query arrived without `turnstile_token`. Frontend lazily mounts Turnstile widget. |
| 18 | `TURNSTILE_FAILED` | `403` | Yes (new token) | Cloudflare Turnstile siteverify failed or returned error (fail-closed when enabled). |
| 19 | `SSRF_BLOCKED` | `403` | No | Custom OpenAI-compatible `custom_base_url` violated scheme (`https` required when `ALLOW_HTTP_CUSTOM_ENDPOINTS=false`), resolved to loopback/RFC1918/link-local/metadata/IPv4-mapped-IPv6/multicast/reserved IP, or attempted redirect. |
| 20 | `PROVIDER_AUTH_FAILED` | `502` | No (fix key) | Upstream provider rejected BYOK/system API key (`401`/`403` upstream). **Never mapped to HTTP `401`** to protect caller's Provena `bearer` session. |
| 21 | `PROVIDER_TIMEOUT` | `504` | Yes | Upstream AI provider exceeded connect/read timeout after fallback exhaustion (or on direct probe). |
| 22 | `VISION_LIMIT_REACHED` | `429` | After cap/BYOK | Vision parsing hit `MAX_VISION_PAGES_PER_JOB` cap (`pending_vision_limit`). Already-parsed pages index immediately; user triggers `continue-vision` or adds BYOK key. |
| 23 | `EXPORT_PDF_FALLBACK_REQUIRED` | `503` | Fallback MD | WeasyPrint subprocess timed out, OOM'd, or is unavailable. `details: { fallback_format: "markdown", reason }` instructs UI to offer instant Markdown download. |
| 24 | `INTERNAL_ERROR` | `500` | Yes | Unhandled server error. Always sanitized copy; full detail logged server-side with `structlog` secret redaction keyed by `request_id`. |

*(Also note: `POST /api/v1/internal/wakeup` returns HTTP `503` when `INTERNAL_WAKEUP_TOKEN` is unset on the server, using `INTERNAL_ERROR` or `FORBIDDEN` copy stating the endpoint is disabled.)*

---

## 5. Dual Upload Strategy (`UPLOAD_STRATEGY` ↔ `NEXT_PUBLIC_UPLOAD_STRATEGY`)

Both strategies share pre-upload checks via `POST /api/v1/workspaces/{workspace_id}/documents/preflight` (batch cap `<= MAX_FILES_PER_BATCH`, per-file size `<= MAX_UPLOAD_SIZE_MB`, extension/MIME allow-list, SHA-256 exact dedup, same-filename version conflict).

### 5.1 `presigned_s3` Mode (Cloud Primary — Bypasses Vercel 4.5 MB Cap)
1. Client calls `POST /api/v1/workspaces/{workspace_id}/documents/preflight` with file metadata + client-computed SHA-256.
   - Response `200`: `{ results: [{ filename, status: "ok" | "duplicate_skip" | "version_conflict" | "rejected", matched_document_id?, error_code?, error_message? }] }`.
   - If `version_conflict`, UI asks user to choose `resolution: "keep_separate" | "supersede"`.
2. Client calls `POST /api/v1/workspaces/{workspace_id}/documents/upload-url` with `{ filename, content_type, size_bytes, content_sha256, resolution? }`.
   - Response `200`:
     ```json
     {
       "upload_url": "https://<neon-or-r2-endpoint>/<bucket>/workspaces/<ws>/uploads/<tmp>?X-Amz-...",
       "storage_key": "workspaces/<ws>/uploads/<tmp>/<sanitized_filename>",
       "expires_in": 900,
       "headers": {
         "Content-Type": "application/pdf",
         "Content-Disposition": "inline; filename=\"policy.pdf\""
       }
     }
     ```
   - Safe `Content-Type` and `Content-Disposition` are **signed into the SigV4 `PUT` request headers** (`inline` for PDF/images; `attachment` or `text/plain; charset=utf-8` for `MD`/`TXT`/`CSV`) because Neon Object Storage notes say `response-*` query overrides on presigned GETs may vary or be ignored.
3. Client uploads bytes directly to Object Storage via **`XMLHttpRequest` `PUT`** (for real byte-level upload progress callbacks), forwarding **every key/value** from `headers` verbatim. **Never** proxy uploads through Next.js/Vercel API routes.
4. Client calls `POST /api/v1/workspaces/{workspace_id}/documents/commit-upload` with `{ storage_key, filename, size_bytes, content_sha256, resolution?, matched_document_id?, tags? }`.
   - Backend validates uploaded object size, magic bytes, SHA-256, PDF encryption/corruption (inside `pdf_worker.py` / heavy-task `Semaphore(1)`), and stored `Content-Type` / `Content-Disposition` metadata. On validation failure, backend **deletes the rejected S3 object immediately** and returns the appropriate `ErrorEnvelope`.
   - On success (`202 Accepted`), creates `documents` + `background_jobs` rows, commits, calls `event.set()` strictly post-commit, and returns the queued document descriptor.

### 5.2 `direct_backend` Mode (Local Docker Default)
1. Client runs the identical `POST /preflight` check.
2. Client streams `multipart/form-data` directly to `POST /api/v1/workspaces/{workspace_id}/documents/upload` (file part + optional `resolution`, `matched_document_id`, `tags`).
3. Backend streams chunks straight to `LocalObjectStorage` (never buffering full 50 MB in RAM), runs identical validation/dedup/conflict logic, commits `documents` + `background_jobs`, calls `event.set()` post-commit, and returns `202 Accepted`.

### 5.3 Mode Gating
Calling `upload-url` / `commit-upload` when `UPLOAD_STRATEGY=direct_backend`, or calling `/upload` when `UPLOAD_STRATEGY=presigned_s3`, fails closed with `422 VALIDATION_ERROR` (details identifying active `upload_strategy`).

---

## 6. Authenticated PDF & Asset Delivery (JSON URL-Minting — Zero `302` Redirects)

`<img>` tags and `pdfjs-dist` cannot reliably send `Authorization: Bearer` headers across origins, and `302` redirects leak or break auth semantics. Provena **never** serves authenticated files or crops via `302` redirects.

### 6.1 JSON URL-Minting Payload Shape
Returned by `GET /api/v1/documents/{document_id}/original-url`, `GET /api/v1/assets/{asset_id}/url`, and **inlined** inside `GET /api/v1/documents/{document_id}/pages/{page_number}` (`page_render` and each item in `assets[]`) to avoid N+1 round-trips:

```json
{
  "url": "https://<api-or-s3-origin>/...",
  "expires_in": 900,
  "content_type": "application/pdf"
}
```
- **Client Caching:** TanStack Query keeps `staleTime < expires_in` and executes a **one-shot `403`/`401` URL refresh** if a signed URL expires mid-session.
- **Cross-Origin `pdfjs-dist`:** Passes `withCredentials: false` when fetching presigned S3 GET URLs (`s3` mode).
- **Named Downloads:** **"Download Original"** falls back to `fetch` + `Blob` object URL if a presigned GET lacks the desired download filename header.

### 6.2 `s3` Mode vs `local` HMAC Signed URL Format

| Storage Mode | Minted URL Format | Security & Headers |
| :--- | :--- | :--- |
| `STORAGE_BACKEND=s3` (Neon / R2 / MinIO) | Presigned S3 GET URL (path-style regional endpoint when `S3_ADDRESSING_STYLE=path`, TTL `PRESIGN_EXPIRES_SECONDS`). | Safe `Content-Type` / `Content-Disposition` set at upload `PUT` time. Bucket CORS allows `GET`/`HEAD`/`PUT`, headers `Content-Type`/`Content-Disposition`/`Range`, exposes `Accept-Ranges`/`Content-Length`/`Content-Range`. |
| `STORAGE_BACKEND=local` (Local Docker) | Full absolute URL built from `PUBLIC_BACKEND_ORIGIN`: `{PUBLIC_BACKEND_ORIGIN}/api/v1/documents/{document_id}/original?exp={unix_ts}&sig={hex}` or `{PUBLIC_BACKEND_ORIGIN}/api/v1/assets/{asset_id}?exp={unix_ts}&sig={hex}`. | Signed with dedicated **`ASSET_URL_SIGNING_KEY`** (`HMAC-SHA256`) over canonical message **`"{resource_type}:{resource_id}:{exp}"`** where `resource_type` is `"original"` or `"asset"` (prevents cross-resource signature replay!). Verified via `hmac.compare_digest`. Returns `404` if `STORAGE_BACKEND != local` or deleted; `401` if expired/missing; `403` if tampered/replayed. Emits `Referrer-Policy: no-referrer`, `Cache-Control: private`, `X-Content-Type-Options: nosniff`, safe `Content-Disposition`, and **Starlette `>=0.49.1` HTTP Range support (`206 Partial Content`)**. |

### 6.3 Internal `provena-asset:<asset_id>` Markdown Convention
- **Screen 4 (`SyncedMarkdownPanel`):** Embedded chart/diagram crops appear in `document_pages.markdown_content` as `![caption](provena-asset:<asset_id>)`. Client applies a custom `rehype-sanitize` schema (`protocols: { ...defaultSchema.protocols, src: ['provena-asset'] }`, stripping external `http`/`https`/`data`/`javascript` images), custom `urlTransform`, and custom `img` renderer keyed strictly to inlined `assets[].url`.
- **Screen 2 (`Chat`):** Chat Markdown `rehype-sanitize` schema omits `img` (`protocols.src = []`) so assistant replies cannot load untrusted external images or dangling `provena-asset:` tags. Source Inspector Tab 1 fetches chart crops explicitly from `GET /api/v1/documents/{document_id}/pages/{primary_page}`.

---

## 7. Complete REST Endpoint Reference (`/api/v1` — 66 Endpoints)

### 7.1 Health & Internal Operations (3 Endpoints)

| Method & Path | Auth Scope | Request Summary | Response Summary | Error Codes |
| :--- | :--- | :--- | :--- | :--- |
| `GET /api/v1/health` | `public` | None. Render health-check target (`5s` timeout; **strictly DB-free**, never point Render at `/ready`). | `200`: `{ status: "ok", version, job_runner_mode }` | — |
| `GET /api/v1/ready` | `public` | None. | `200`: `{ status: "ready", db_ok, pgvector_extversion, storage_ok, indexed_embedding_dims[], missing_hnsw_indexes[] }` (`503` if degraded) | `INTERNAL_ERROR` |
| `POST /api/v1/internal/wakeup` | `internal_token` | Header: `X-Internal-Wakeup-Token: <INTERNAL_WAKEUP_TOKEN>`. Empty body. | `200`: `{ swept_stale_leases, woke_runner: true }` (sweeps expired leases + sets in-process `asyncio.Event`) | `FORBIDDEN` (`403` bad/missing token), `INTERNAL_ERROR` (`503` env unset) |

### 7.2 Auth & Session (5 Endpoints)

| Method & Path | Auth Scope | Request Summary | Response Summary | Error Codes |
| :--- | :--- | :--- | :--- | :--- |
| `POST /api/v1/auth/session` | `public` | Optional existing cookie/`Authorization` header. | `200`: `{ session_id, is_anonymous, user_id?, email?, auth_transport, session_token? }` (`session_token` returned **only** in `bearer` mode; cookie set in `cookie` mode) | `INTERNAL_ERROR` |
| `POST /api/v1/auth/register` | `session` | `{ email, password }`. Upgrades current anonymous session atomically (workspaces + conversations + BYOK creds via `rebind_credential_owner`). | `201`: `{ user_id, email, is_anonymous: false, migrated_workspaces, migrated_credentials, session_token? }` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN` |
| `POST /api/v1/auth/login` | `public` *(opt `session`)* | `{ email, password, merge_anonymous_workspaces?: bool }`. | `200`: `{ user_id, email, is_anonymous: false, merged_workspaces, session_token? }` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN` |
| `POST /api/v1/auth/logout` | `session` | Empty body. Revokes DB session row; clears cookie in `cookie` mode. | `200`: `{ ok: true }` | `UNAUTHORIZED`, `FORBIDDEN` |
| `GET /api/v1/auth/me` | `session` | None. | `200`: `{ session_id, user_id?, email?, is_anonymous, auth_transport, turnstile_mode, upload_strategy, privacy_notices[] }` | `UNAUTHORIZED` |

### 7.3 Demo (1 Endpoint)

| Method & Path | Auth Scope | Request Summary | Response Summary | Error Codes |
| :--- | :--- | :--- | :--- | :--- |
| `GET /api/v1/demo` | `public` *(opt `session`)* | None. | `200`: `{ workspace_id, workspace_name, demo_corpus_hash, document_count, documents[] (filename, doc_type, document_year, page_count), starter_prompts[3] (id, badge_type, title, prompt, is_cached), rate_limit_snapshot: { remaining_session, remaining_global_daily, resets_at }, turnstile_mode, privacy_notice }` | `NOT_FOUND`, `INTERNAL_ERROR` |

### 7.4 Workspaces (6 Endpoints)

| Method & Path | Auth Scope | Request Summary | Response Summary | Error Codes |
| :--- | :--- | :--- | :--- | :--- |
| `GET /api/v1/workspaces` | `session` | None. | `200`: `{ items: [{ id, name, description, is_demo, embedding_profile_id, reindex_required, document_count, ready_document_count, created_at, updated_at }] }` | `UNAUTHORIZED` |
| `POST /api/v1/workspaces` | `session` | `{ name, description? }`. | `201`: workspace summary object | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN` |
| `PATCH /api/v1/workspaces/{workspace_id}` | `owner_only`, `demo_blocked` | `{ name?, description? }`. | `200`: updated workspace summary | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `DELETE /api/v1/workspaces/{workspace_id}` | `owner_only`, `demo_blocked` | None. Hard-deletes DB cascade + object-storage prefix `workspaces/{id}/`. | `200`: `{ deleted: true, workspace_id }` | `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/workspaces/{workspace_id}/load-sample` | `owner_only`, `demo_blocked` | Empty body. Instant zero-quota clone of canonical sample pack into empty user workspace (`0` LLM/Vision calls). | `200`: `{ cloned_document_count, documents[] }` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/workspaces/{workspace_id}/reindex` | `owner_only`, `demo_blocked` | Optional `{ target_embedding_profile_id? }`. Enqueues atomic blue/green workspace re-index job. | `202`: `{ job_id, status: "queued", target_embedding_profile_id }` | `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND`, `VALIDATION_ERROR` |

### 7.5 Documents & Ingestion Queue (13 Endpoints)

| Method & Path | Auth Scope | Request Summary | Response Summary | Error Codes |
| :--- | :--- | :--- | :--- | :--- |
| `GET /api/v1/workspaces/{workspace_id}/documents` | `session` *(Demo readable; personal `owner_only`)* | Query: `q`, `status`, `doc_type`, `tag`, `sort`, `page`, `page_size`. | `200`: paginated `{ items, total, page, page_size, has_more, facets }` (each item includes `id`, `filename`, `doc_type`, `page_count`, `size_bytes`, `status`, `tags[]`, `document_date`, `document_year`, `date_source`, `version_label`, `supersedes_document_ids[]`, `has_low_ocr_pages`, `ready_pages`, `failed_pages`, `pending_vision_pages`, `error_code`, `error_message`, `created_at`, `updated_at`) | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `POST /api/v1/workspaces/{workspace_id}/documents/preflight` | `owner_only`, `demo_blocked` | `{ files: [{ filename, content_type, size_bytes, content_sha256 }] }`. | `200`: `{ max_upload_size_mb, max_files_per_batch, results: [{ filename, status: "ok"\|"duplicate_skip"\|"version_conflict"\|"rejected", matched_document_id?, error_code?, error_message? }] }` | `VALIDATION_ERROR`, `TOO_MANY_FILES`, `FILE_TOO_LARGE`, `UNSUPPORTED_FILE_TYPE`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/workspaces/{workspace_id}/documents/upload-url` | `owner_only`, `demo_blocked` | **`presigned_s3` mode only.** `{ filename, content_type, size_bytes, content_sha256, resolution?, matched_document_id? }`. | `200`: `{ upload_url, storage_key, expires_in, headers }` (SigV4-signed `Content-Type` / `Content-Disposition`) | `VALIDATION_ERROR`, `FILE_TOO_LARGE`, `UNSUPPORTED_FILE_TYPE`, `DUPLICATE_SKIPPED`, `VERSION_CONFLICT`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/workspaces/{workspace_id}/documents/commit-upload` | `owner_only`, `demo_blocked` | **`presigned_s3` mode only.** `{ storage_key, filename, size_bytes, content_sha256, resolution?, matched_document_id?, tags? }`. | `202`: `{ document, job_id }` (deletes rejected S3 object immediately on failure) | `VALIDATION_ERROR`, `FILE_TOO_LARGE`, `UNSUPPORTED_FILE_TYPE`, `ENCRYPTED_OR_CORRUPTED_FILE`, `DUPLICATE_SKIPPED`, `VERSION_CONFLICT`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/workspaces/{workspace_id}/documents/upload` | `owner_only`, `demo_blocked` | **`direct_backend` mode only.** `multipart/form-data`: `file`, optional `resolution` (`keep_separate`\|`supersede`), `matched_document_id`, `tags`. Streamed without 50 MB RAM buffering. | `202`: `{ document, job_id }` | `VALIDATION_ERROR`, `FILE_TOO_LARGE`, `TOO_MANY_FILES`, `UNSUPPORTED_FILE_TYPE`, `ENCRYPTED_OR_CORRUPTED_FILE`, `DUPLICATE_SKIPPED`, `VERSION_CONFLICT`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `GET /api/v1/workspaces/{workspace_id}/documents/events` | `session` *(Demo readable; personal `owner_only`)* | **SSE Stream** (`fetch` + `ReadableStream`). Optional `?document_id=...`. Closes cleanly once all active jobs reach terminal states (Neon scale-to-zero safety). | `200` `text/event-stream`: `doc_status`, `page_progress`, `heartbeat` (see §8.2) | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `PATCH /api/v1/documents/{document_id}` | `owner_only`, `demo_blocked` | `{ tags?, document_date?, document_year?, supersedes_document_ids? }` (`document_date`/`year` sets `date_source='user'`). | `200`: updated document descriptor | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/documents/{document_id}/cancel` | `owner_only`, `demo_blocked` | Empty body. Cooperative cancel between pages. | `200`: `{ document_id, status: "cancelled", job_id }` | `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/documents/{document_id}/retry-failed-pages` | `owner_only`, `demo_blocked` | Empty body. Re-queues strictly `failed` pages without re-parsing `ready` pages. | `202`: `{ document_id, job_id, queued_pages }` | `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND`, `VALIDATION_ERROR` |
| `POST /api/v1/documents/{document_id}/continue-vision` | `owner_only`, `demo_blocked` | Optional `{ max_pages?, use_byok_override?: bool }`. Resumes `pending_vision_limit` pages. | `202`: `{ document_id, job_id, queued_pages }` | `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND`, `VISION_LIMIT_REACHED`, `VALIDATION_ERROR` |
| `POST /api/v1/documents/{document_id}/reindex` | `owner_only`, `demo_blocked` | Empty body. Re-parses/re-chunks/re-embeds single document. | `202`: `{ document_id, job_id, status: "queued" }` | `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `DELETE /api/v1/documents/{document_id}` | `owner_only`, `demo_blocked` | None. Hard-deletes doc + pages + assets + chunks + embeddings + relations + storage objects. | `200`: `{ deleted: true, document_id }` | `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/workspaces/{workspace_id}/documents/bulk` | `owner_only`, `demo_blocked` | `{ action: "add_tag"\|"delete_selected", document_ids[], tag? }`. | `200`: `{ action, affected_count, document_ids[] }` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |

### 7.6 Document Inspector & Signed Asset Delivery (6 Endpoints)

| Method & Path | Auth Scope | Request Summary | Response Summary | Error Codes |
| :--- | :--- | :--- | :--- | :--- |
| `GET /api/v1/documents/{document_id}/pages` | `session` *(Demo readable; personal `owner_only`)* | None. | `200`: `{ document_id, page_count, items: [{ page_number, extraction_mode, triage_reason, status, low_ocr_confidence, has_tables, has_charts, last_error? }] }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `GET /api/v1/documents/{document_id}/pages/{page_number}` | `session` *(Demo readable; personal `owner_only`)* | Path: `page_number >= 1`. Triggers lazy page render under shared heavy-task `Semaphore(1)` if absent. | `200`: `{ document_id, page_number, extraction_mode, triage_reason, status, markdown_content (un-stitched!), ocr_confidence, low_ocr_confidence, has_tables, has_charts, page_render: { url, expires_in, content_type } \| null, assets: [{ id, asset_type, caption, crop_bbox_json?, url, expires_in, content_type }] }` (zero N+1 calls!) | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `GET /api/v1/documents/{document_id}/original-url` | `session` *(Demo readable; personal `owner_only`)* | None. **JSON URL-minting (zero `302` redirect).** | `200`: `{ url, expires_in, content_type }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `GET /api/v1/assets/{asset_id}/url` | `session` *(Demo readable; personal `owner_only`)* | None. **JSON URL-minting (zero `302` redirect).** | `200`: `{ url, expires_in, content_type }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `GET /api/v1/documents/{document_id}/original` | `signed_url` | Query: `?exp=<unix>&sig=<hex>`. Signs `"original:{document_id}:{exp}"`. Optional HTTP `Range:` header. | `200` / `206 Partial Content` binary stream with `Referrer-Policy: no-referrer`, `Cache-Control: private`, `X-Content-Type-Options: nosniff`, safe `Content-Disposition`. | `NOT_FOUND` (`STORAGE_BACKEND != local` or deleted), `UNAUTHORIZED` (expired/missing), `FORBIDDEN` (tampered/replayed) |
| `GET /api/v1/assets/{asset_id}` | `signed_url` | Query: `?exp=<unix>&sig=<hex>`. Signs `"asset:{asset_id}:{exp}"`. Optional HTTP `Range:` header. | `200` / `206 Partial Content` image/asset stream with identical security headers. | `NOT_FOUND` (`STORAGE_BACKEND != local` or deleted), `UNAUTHORIZED` (expired/missing), `FORBIDDEN` (tampered/replayed) |

### 7.7 Chat Workbench & Report Export (10 Endpoints)

| Method & Path | Auth Scope | Request Summary | Response Summary | Error Codes |
| :--- | :--- | :--- | :--- | :--- |
| `GET /api/v1/workspaces/{workspace_id}/conversations` | `owner_only` *(strictly caller-scoped even in Demo!)* | Query: `page`, `page_size`. | `200`: paginated `{ items: [{ id, workspace_id, title, title_source, scope_mode, scope_document_ids[], scope_tags[], created_at, updated_at }], total, page, page_size, has_more }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `POST /api/v1/workspaces/{workspace_id}/conversations` | `session` *(allowed inside Demo, scoped to caller)* | `{ title?, scope_mode?: "all"\|"documents"\|"tags", scope_document_ids?: uuid[], scope_tags?: string[] }`. | `201`: conversation object | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `PATCH /api/v1/conversations/{conversation_id}` | `owner_only` | `{ title?, scope_mode?, scope_document_ids?, scope_tags? }`. | `200`: updated conversation object | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `DELETE /api/v1/conversations/{conversation_id}` | `owner_only` | None. Hard-deletes conversation + messages + citations + trace steps. | `200`: `{ deleted: true, conversation_id }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `GET /api/v1/conversations/{conversation_id}/messages` | `owner_only` | Query: `page`, `page_size` (default `page_size=50`). | `200`: paginated `{ items: [{ id, role, content_markdown, status, confidence, cross_checked_doc_count, conflict_status, conflict_summary, abstained, is_cached_demo, pipeline_mode, provider_id, model_id, latency_ms, input_tokens, output_tokens, estimated_cost_usd, failover_events[], citations[], error_code, created_at }], ... }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `POST /api/v1/conversations/{conversation_id}/query` | `owner_only` | **SSE Stream** (`fetch` + `ReadableStream`). `{ prompt, scope_mode?, scope_document_ids?, scope_tags?, starter_prompt_id?, turnstile_token?, pipeline_mode? }`. Client disconnect cancels upstream provider call. | `200` `text/event-stream`: `meta`, `status`, `trace_step`, `token`, `citation`, `failover_toast`, `done`, `error` (see §8.1). Pre-stream rejects return JSON `ErrorEnvelope`. | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND`, `WORKSPACE_EMPTY`, `REINDEX_REQUIRED`, `TURNSTILE_REQUIRED`, `TURNSTILE_FAILED`, `DEMO_RATE_LIMITED`, `DEMO_QUOTA_EXHAUSTED`, `ALL_PROVIDERS_RATE_LIMITED`, `PROVIDER_AUTH_FAILED`, `PROVIDER_TIMEOUT`, `INTERNAL_ERROR` |
| `POST /api/v1/messages/{message_id}/stop` | `owner_only` | Empty body. Cooperative cancellation signal for active stream. | `200`: `{ message_id, status: "stopped" }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `GET /api/v1/messages/{message_id}/trace` | `owner_only` | None. | `200`: `{ message_id, steps: [{ step_order, step_type, label, referenced_files[], retrieved_count, kept_count, duration_ms, status, summary }] }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `POST /api/v1/messages/{message_id}/export` | `owner_only` | `{ format: "markdown"\|"pdf" }`. Secret-scrubbed, includes badges, inline citations & bibliography. | `200`: `text/markdown; charset=utf-8` or `application/pdf` bytes with `Content-Disposition: attachment; filename="..."` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND`, `EXPORT_PDF_FALLBACK_REQUIRED` |
| `POST /api/v1/conversations/{conversation_id}/export` | `owner_only` | `{ format: "markdown"\|"pdf" }`. Full thread export (subprocess WeasyPrint with Bengali `Noto Sans Bengali` shaping). | `200`: `text/markdown; charset=utf-8` or `application/pdf` bytes with `Content-Disposition: attachment; filename="..."` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND`, `EXPORT_PDF_FALLBACK_REQUIRED` |

### 7.8 Automated Evaluation Harness (14 Endpoints)

| Method & Path | Auth Scope | Request Summary | Response Summary | Error Codes |
| :--- | :--- | :--- | :--- | :--- |
| `GET /api/v1/workspaces/{workspace_id}/eval/datasets` | `session` *(Demo readable; personal `owner_only`)* | None. | `200`: `{ items: [{ id, name, description, is_seeded_demo, case_count, run_count, created_at, updated_at }] }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `POST /api/v1/workspaces/{workspace_id}/eval/datasets` | `owner_only`, `demo_blocked` | `{ name, description? }`. | `201`: dataset object | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/eval/datasets/import` | `owner_only`, `demo_blocked` | `{ workspace_id, dataset_id?, name?, format: "csv"\|"json", payload }` (or multipart upload). Strict schema validation. | `201`: `{ dataset_id, imported_count, cases[] }` | `VALIDATION_ERROR` (row/field errors in `details`), `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `GET /api/v1/eval/datasets/{dataset_id}/export` | `session` *(Demo readable; personal `owner_only`)* | Query: `?format=csv\|json`. | `200`: `text/csv` or `application/json` attachment | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `POST /api/v1/eval/datasets/{dataset_id}/cases` | `owner_only`, `demo_blocked` | `{ case_code, category, question, expected_answer, expected_sources[], should_abstain }`. | `201`: case object | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `PATCH /api/v1/eval/cases/{case_id}` | `owner_only`, `demo_blocked` | Partial fields of eval case. | `200`: updated case object | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `DELETE /api/v1/eval/cases/{case_id}` | `owner_only`, `demo_blocked` | None. | `200`: `{ deleted: true, case_id }` | `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/eval/datasets/{dataset_id}/runs` | `owner_only`, `demo_blocked` | `{ pipeline_mode: "provena"\|"basic_baseline", pacing_delay_ms?, judge_provider_id?, judge_model_id? }`. | `202`: `{ run_id, job_id, status: "queued", total_cases }` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND`, `WORKSPACE_EMPTY`, `REINDEX_REQUIRED` |
| `POST /api/v1/eval/runs/{run_id}/resume` | `owner_only`, `demo_blocked` | Empty body. Resumes `paused_rate_limit` / `failed` run from first pending checkpointed row. | `202`: `{ run_id, job_id, status: "queued", remaining_cases }` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `POST /api/v1/eval/runs/{run_id}/cancel` | `owner_only`, `demo_blocked` | Empty body. Stops gracefully after current row checkpoint. | `200`: `{ run_id, status: "cancelled" }` | `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| `GET /api/v1/eval/datasets/{dataset_id}/runs` | `session` *(Demo readable; personal `owner_only`)* | None. | `200`: `{ items: [{ id, pipeline_mode, status, total_cases, completed_cases, avg_retrieval_recall, avg_faithfulness, avg_answer_correctness, abstain_accuracy, avg_inference_latency_ms, avg_pacing_delay_ms, total_cost_usd, started_at, completed_at }] }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `GET /api/v1/eval/runs/{run_id}` | `session` *(Demo readable; personal `owner_only`)* | Query: `category`, `status`, `page`, `page_size`. | `200`: `{ run (5-KPI scorecard; avg_inference_latency_ms strictly excludes pacing_delay_ms!), items (results[]), total, page, page_size, has_more }` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `GET /api/v1/eval/compare` | `session` *(Demo readable; personal `owner_only`)* | Query: `baseline_run_id`, `candidate_run_id`. | `200`: `{ baseline, candidate, deltas: { retrieval_recall, faithfulness, answer_correctness, abstain_accuracy, avg_inference_latency_ms, total_cost_usd }, by_category: {} }` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `PATCH /api/v1/eval/results/{result_id}` | `owner_only`, `demo_blocked` | `{ root_cause_tag: "none"\|"ingestion"\|"retrieval"\|"reasoning"\|"hallucination", root_cause_note? }`. | `200`: updated eval result row | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN`, `DEMO_READ_ONLY`, `NOT_FOUND` |

### 7.9 AI Providers & BYOK Settings (8 Endpoints)

| Method & Path | Auth Scope | Request Summary | Response Summary | Error Codes |
| :--- | :--- | :--- | :--- | :--- |
| `GET /api/v1/providers/catalog` | `public` | None. Zero secrets. | `200`: `{ providers[], models[], embedding_profiles[], supported_indexed_embedding_dims[], pricing_summary }` (includes `verification_status`, `verified_at`, capability flags, TPM/context caps, `privacy_tier`, `privacy_notice`) | `INTERNAL_ERROR` |
| `GET /api/v1/providers/settings` | `session` / `owner_only` | None. | `200`: `{ credentials[] (masked_preview, key_last4, has_key, custom_base_url, is_active, data_collection_deny, last_test_* — zero plaintext!), routing_matrix, fallback_priorities[], cooldowns[] }` | `UNAUTHORIZED` |
| `PUT /api/v1/providers/{provider_id}/credential` | `session` / `owner_only` | `{ api_key?, custom_base_url?, is_active, data_collection_deny }`. Scoped strictly to caller's own session/account (never mutates system keys!). | `200`: masked credential card (`masked_preview`, `key_last4`, `is_active`, `data_collection_deny`) | `VALIDATION_ERROR`, `SSRF_BLOCKED`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `DELETE /api/v1/providers/{provider_id}/credential` | `session` / `owner_only` | None. Deletes caller key & reverts to system pool if eligible. | `200`: `{ deleted: true, provider_id }` | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| `POST /api/v1/providers/{provider_id}/test` | `session` / `owner_only` | Optional `{ custom_base_url?, api_key? }` (probes saved key if omitted). SSRF-safe live probe. | `200`: `{ ok, latency_ms, error_code?, error_message? }` (probe failures return `200 ok:false` — never HTTP `401`!) | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND`, `VALIDATION_ERROR` |
| `PUT /api/v1/providers/routing` | `session` / `owner_only` | `{ assignments: [{ role: "vision_parser"\|"fast_router"\|"final_synthesizer"\|"embedding"\|"reranker"\|"eval_judge", provider_id, model_id }] }`. | `200`: `{ routing_matrix, reindex_required, affected_workspace_ids[] }` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN` |
| `PUT /api/v1/providers/fallback-order` | `session` / `owner_only` | `{ role_group: "llm"\|"vision"\|"embedding"\|"reranker", items: [{ provider_id, model_id, priority_order, is_enabled }] }`. | `200`: `{ role_group, items[] }` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN` |
| `GET /api/v1/providers/usage` | `session` / `owner_only` | Query: `window=24h\|7d\|30d\|all` (or `from`/`to` ISO dates). | `200`: `{ window, totals: { requests, input_tokens, output_tokens, failover_count, estimated_cost_usd }, by_provider[] }` | `VALIDATION_ERROR`, `UNAUTHORIZED` |

---

## 8. SSE Streaming Contract (`fetch` + `ReadableStream`, Never `EventSource`)

- **Why never `EventSource`:** Native `EventSource` cannot send `POST` bodies or `Authorization: Bearer` headers. Both streams **must** be consumed with `fetch()` + `ReadableStream` + `AbortController` + incremental `new TextDecoder("utf-8").decode(chunk, { stream: true })` (safe for multi-byte Bengali UTF-8 codepoints split across network chunks).
- **Mandatory Response Headers:**
  - `Content-Type: text/event-stream; charset=utf-8`
  - `Cache-Control: no-cache`
  - `X-Accel-Buffering: no` (disables Nginx/Render proxy buffering)
- **Wire Frame Format:** Standard SSE framing (`event: <name>\ndata: <single-line-json>\n\n`), validated against [sse-events.schema.json](file:///g:/programming/provena/contracts/sse-events.schema.json) as `{ "event": "<name>", "data": { ... } }`.
- **Disconnection & Neon Scale-to-Zero Safety:**
  - Chat stream detects ASGI disconnect (`request.is_disconnected()`) and `/stop` calls, immediately aborting upstream provider HTTP streams and releasing Demo concurrency slots in `finally`.
  - Ingestion stream polls/subscribes **only while the client is connected AND non-terminal jobs exist**, closing cleanly once jobs reach terminal states so an idle open browser tab never prevents Neon from scaling to zero after 5 minutes.

### 8.1 Chat Query SSE (`POST /api/v1/conversations/{conversation_id}/query` — 8 Events)

| Event Name | Required Fields | Optional / Nullable Fields | Key Enums / Constraints |
| :--- | :--- | :--- | :--- |
| `meta` | `message_id`, `conversation_id`, `pipeline_mode`, `is_cached_demo` | `auto_title?` (`string \| null`) | `pipeline_mode`: `provena` \| `basic_baseline` |
| `status` | `stage`, `label`, `doc_count`, `referenced_files[]` | — | `doc_count >= 0`; powers live pills (e.g., `"Cross-checking Amendment_2025.pdf..."`) |
| `trace_step` | `step_order`, `step_type`, `label`, `referenced_files[]`, `retrieved_count`, `kept_count`, `duration_ms`, `status`, `summary` | — | `step_type`: 11 values matching `trace_steps.step_type`; `status`: `running` \| `ok` \| `skipped` \| `warning` \| `error`; `summary`: structured object (supports `sub_queries[]`, `note`, `rewrite_query`, `input`, `output`) |
| `token` | `delta` | — | Non-empty Markdown UTF-8 string chunk (English/Bengali safe); inline citation markers use `[[c1]]`, `[[c2]]`, ... (see wire rule below) |
| `citation` | `citation_key`, `document_id`, `document_filename`, `primary_page`, `page_numbers[]`, `section_heading`, `excerpt`, `low_ocr_confidence` | `section_heading` nullable | `citation_key`: canonical `c1`, `c2`, ... (`c<N>`); `primary_page >= 1`; `page_numbers[]`: unique ints `>= 1`, `minItems: 1` (multi-page stitched table provenance) |
| `failover_toast` | `from_provider`, `to_provider`, `reason_code`, `message` | — | `reason_code`: `rate_limited` \| `quota_exhausted` \| `timeout` \| `provider_5xx` \| `connection_error` \| `provider_auth_failed` \| `invalid_response` \| `token_budget_exceeded` \| `cooldown_skip` \| `model_unavailable` |
| `done` | `message_id`, `confidence`, `cross_checked_doc_count`, `conflict_status`, `abstained`, `provider_id`, `model_id`, `latency_ms`, `input_tokens`, `output_tokens`, `estimated_cost_usd`, `citations[]`, `is_cached_demo` | `conflict_summary?` (`object \| null`); `provider_id`, `model_id`, `estimated_cost_usd` nullable | `confidence`: `high` \| `medium` \| `not_found`; `conflict_status`: `none` \| `update_detected` \| `unresolved_conflict`; `estimated_cost_usd`: `0.0` (free tier) or `null` (unknown custom endpoint) |
| `error` | `code`, `message`, `partial_saved` | `retry_after_seconds?` (`int >= 0 \| null`) | `code`: exact 24-value enum from §4.2 |

Example wire frames (UTF-8 Bengali safe):
```text
event: status
data: {"stage":"search_hop","label":"Cross-checking BRPD_Circular_14_2025.pdf...","doc_count":3,"referenced_files":["SME_Loan_Policy_2023.pdf","Annexure_B_Interest_Rates.pdf","BRPD_Circular_14_2025.pdf"]}

event: token
data: {"delta":"বাংলাদেশ ব্যাংকের BRPD-14 অনুযায়ী "}
```

#### Inline Citation Marker Wire Rule (`[[cN]]`)
- **Canonical Format:** `citation.citation_key` values take the canonical form `c1`, `c2`, ... (`c<N>`, `N >= 1`). In both streamed `token.delta` chunks and persisted `messages.content_markdown`, models **must** emit inline citation markers strictly as `[[c1]]`, `[[c2]]`, etc. (i.e., `[[<citation_key>]]`, matching `citation.citation_key` without extra spaces or double-wrapping).
- **Verification Scope (`P15` `citation_verifier` vs `P18` Judge):** Deterministic `citation_verifier` checks membership strictly against the exact retrieved candidate pool (`document_id`, `chunk_id`, `primary_page`, `page_numbers[]`) — it does **not** perform semantic NLI. Claim-level grounding support against cited excerpts is evaluated quantitatively by the `P18` faithfulness judge. Only verified citations are persisted in `message_citations` and emitted in `citation` / `done.citations[]`.
- **Frontend Rendering & Unverified Marker Stripping (`P24`):** During streaming, the client renders verified `[[cN]]` markers (once the matching `citation` event has arrived) as clickable `[filename, p.X]` citation pills. Once the terminal `done` event arrives, any remaining unverified or orphaned `[[c...]]` markers without a matching entry in `done.citations[]` **must** be hidden/stripped from rendered output (and never left as raw `[[cN]]` tokens).

### 8.2 Ingestion Progress SSE (`GET /api/v1/workspaces/{workspace_id}/documents/events` — 3 Events)

| Event Name | Required Fields | Optional / Nullable Fields | Key Enums / Constraints |
| :--- | :--- | :--- | :--- |
| `doc_status` | `document_id`, `status`, `page_count`, `ready_pages`, `failed_pages`, `pending_vision_pages`, `current_stage`, `message` | — | `status`: `queued` \| `triage` \| `processing` \| `partial` \| `pending_vision_limit` \| `ready` \| `failed` \| `cancelled` |
| `page_progress` | `document_id`, `page_number`, `status`, `extraction_mode`, `low_ocr_confidence` | `error_message?` (`string \| null`) | `status`: `queued` \| `processing` \| `ready` \| `failed` \| `pending_vision_limit` \| `skipped`; `extraction_mode`: `digital` \| `vision` \| `skipped_blank` \| `text_direct` \| **`null`** (strictly pre-triage `queued`/`failed`) |
| `heartbeat` | `ts` | — | RFC 3339 UTC timestamp (`Z` or `+00:00`, enforced via regex `pattern` + `format: "date-time"`) |

---

## 9. PRD-to-Endpoint Traceability Matrix

### 9.1 All 6 PRD Screens (`§4`) & Actions

| Screen | UI Element / Action / State | Mapped Endpoint(s) / SSE | Error Codes Handled |
| :--- | :--- | :--- | :--- |
| **Screen 1 — Landing / Pre-Loaded Demo Workspace** | Load Demo Workspace preview (dynamic 3–5 docs), 3 starter prompts w/ `is_cached` label, rate-limit hint, Loading/Error retry | `POST /api/v1/auth/session`, `GET /api/v1/demo` | `NOT_FOUND`, `INTERNAL_ERROR` |
| | Click starter prompt (routes straight to `/chat` & streams) | `POST /api/v1/workspaces/{workspace_id}/conversations` → `POST /api/v1/conversations/{conversation_id}/query` (SSE) | `DEMO_RATE_LIMITED`, `DEMO_QUOTA_EXHAUSTED`, `TURNSTILE_REQUIRED`, `TURNSTILE_FAILED` |
| | `+ Create Your Own Workspace` | `POST /api/v1/workspaces` | `VALIDATION_ERROR`, `UNAUTHORIZED` |
| **Screen 2 — 3-Pane Analytical Chat Workbench** | Left Sidebar: Workspace Switcher (`+ New`, rename, delete, dynamic doc counts) | `GET /api/v1/workspaces`, `POST /api/v1/workspaces`, `PATCH /api/v1/workspaces/{workspace_id}`, `DELETE /api/v1/workspaces/{workspace_id}` | `DEMO_READ_ONLY`, `NOT_FOUND`, `VALIDATION_ERROR` |
| | Optional Account Upgrade / Login / Logout / Clear Session | `GET /api/v1/auth/me`, `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/logout` | `VALIDATION_ERROR`, `UNAUTHORIZED`, `FORBIDDEN` |
| | Saved Chat History (auto-title, inline rename, delete, load messages) | `GET /api/v1/workspaces/{workspace_id}/conversations`, `PATCH /api/v1/conversations/{conversation_id}`, `DELETE /api/v1/conversations/{conversation_id}`, `GET /api/v1/conversations/{conversation_id}/messages` | `NOT_FOUND`, `FORBIDDEN`, `VALIDATION_ERROR` |
| | Scope Selector (`All Documents (N)` / files / tags) | `GET /api/v1/workspaces/{workspace_id}/documents`, `PATCH /api/v1/conversations/{conversation_id}` | `NOT_FOUND` |
| | Composer Send (EN/BN), live status pills, streaming Markdown + citation pills, Stop Generation, Turnstile lazy gate | `POST /api/v1/conversations/{conversation_id}/query` (SSE: `meta`, `status`, `trace_step`, `token`, `citation`, `failover_toast`, `done`, `error`), `POST /api/v1/messages/{message_id}/stop` | `VALIDATION_ERROR`, `WORKSPACE_EMPTY`, `REINDEX_REQUIRED`, `TURNSTILE_REQUIRED`, `TURNSTILE_FAILED`, `DEMO_RATE_LIMITED`, `DEMO_QUOTA_EXHAUSTED`, `ALL_PROVIDERS_RATE_LIMITED`, `PROVIDER_AUTH_FAILED`, `PROVIDER_TIMEOUT`, `INTERNAL_ERROR` |
| | Transparency Footer `Export Report` (single answer or full thread, MD / PDF) | `POST /api/v1/messages/{message_id}/export`, `POST /api/v1/conversations/{conversation_id}/export` | `EXPORT_PDF_FALLBACK_REQUIRED`, `NOT_FOUND` |
| | Right Inspector Tab 1 (Source Inspector + optional chart crop) & Tab 2 (Decision Trace live/replay) | `GET /api/v1/documents/{document_id}/pages/{page_number}`, `GET /api/v1/messages/{message_id}/trace` | `NOT_FOUND`, `FORBIDDEN` |
| **Screen 3 — Document Library & Upload Manager** | Multi-file Dropzone + preflight + dual upload (`presigned_s3` / `direct_backend`) + Version Conflict modal | `POST .../documents/preflight`, `POST .../documents/upload-url` + `POST .../documents/commit-upload` OR `POST .../documents/upload` | `FILE_TOO_LARGE`, `TOO_MANY_FILES`, `UNSUPPORTED_FILE_TYPE`, `ENCRYPTED_OR_CORRUPTED_FILE`, `DUPLICATE_SKIPPED`, `VERSION_CONFLICT`, `DEMO_READ_ONLY` |
| | Live Processing Queue, `Cancel`, `Retry Failed Pages`, `Continue Vision Parsing` | `GET /api/v1/workspaces/{workspace_id}/documents/events` (SSE: `doc_status`, `page_progress`, `heartbeat`), `POST /api/v1/documents/{document_id}/cancel`, `POST /api/v1/documents/{document_id}/retry-failed-pages`, `POST /api/v1/documents/{document_id}/continue-vision` | `VISION_LIMIT_REACHED`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| | Search/Filter Toolbar, Bulk actions (`Add Tag`, `Delete Selected`), Edit Tags/Date/`Supersedes`, `Re-Index`, `Delete` | `GET /api/v1/workspaces/{workspace_id}/documents`, `POST /api/v1/workspaces/{workspace_id}/documents/bulk`, `PATCH /api/v1/documents/{document_id}`, `POST /api/v1/documents/{document_id}/reindex`, `DELETE /api/v1/documents/{document_id}` | `DEMO_READ_ONLY`, `VALIDATION_ERROR`, `NOT_FOUND` |
| | Empty State `"Load Sample Documents"` | `POST /api/v1/workspaces/{workspace_id}/load-sample` | `DEMO_READ_ONLY`, `NOT_FOUND` |
| **Screen 4 — Side-by-Side Document Inspector** | Original PDF/image viewer (zoom, Prev/Next/Jump, Range, Download Original) | `GET /api/v1/documents/{document_id}/original-url`, `GET /api/v1/documents/{document_id}/original` (`local` HMAC), `GET /api/v1/assets/{asset_id}/url`, `GET /api/v1/assets/{asset_id}` (`local` HMAC) | `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND` |
| | Page index + synced un-stitched Markdown + Digital/Vision/Skipped/Low-OCR badge + inlined chart crops | `GET /api/v1/documents/{document_id}/pages`, `GET /api/v1/documents/{document_id}/pages/{page_number}` | `VALIDATION_ERROR`, `NOT_FOUND`, `FORBIDDEN` |
| **Screen 5 — Automated Evaluation Dashboard** | Dataset selector, `+ Import / Create Test Set`, Export CSV/JSON, Case CRUD | `GET/POST /api/v1/workspaces/{workspace_id}/eval/datasets`, `POST /api/v1/eval/datasets/import`, `GET /api/v1/eval/datasets/{dataset_id}/export`, `POST /api/v1/eval/datasets/{dataset_id}/cases`, `PATCH/DELETE /api/v1/eval/cases/{case_id}` | `DEMO_READ_ONLY`, `VALIDATION_ERROR`, `NOT_FOUND` |
| | `Run Evaluation`, `Resume Run`, `Cancel`, 5 KPI Scorecard, A/B Comparison chart, Results Table + Drawer Root-Cause tag | `POST /api/v1/eval/datasets/{dataset_id}/runs`, `POST /api/v1/eval/runs/{run_id}/resume`, `POST /api/v1/eval/runs/{run_id}/cancel`, `GET /api/v1/eval/datasets/{dataset_id}/runs`, `GET /api/v1/eval/runs/{run_id}`, `GET /api/v1/eval/compare`, `PATCH /api/v1/eval/results/{result_id}` | `DEMO_READ_ONLY`, `WORKSPACE_EMPTY`, `REINDEX_REQUIRED`, `ALL_PROVIDERS_RATE_LIMITED`, `VALIDATION_ERROR`, `NOT_FOUND` |
| **Screen 6 — AI Provider & BYOK Settings** | Provider Cards (masked key, save/delete, `Test Connection`, privacy notice) | `GET /api/v1/providers/catalog`, `GET /api/v1/providers/settings`, `PUT/DELETE /api/v1/providers/{provider_id}/credential`, `POST /api/v1/providers/{provider_id}/test` | `SSRF_BLOCKED`, `PROVIDER_AUTH_FAILED`, `PROVIDER_TIMEOUT`, `VALIDATION_ERROR` |
| | Task-Based Routing Matrix + `Re-index Workspace Required` banner | `PUT /api/v1/providers/routing`, `POST /api/v1/workspaces/{workspace_id}/reindex` | `VALIDATION_ERROR`, `DEMO_READ_ONLY`, `NOT_FOUND` |
| | Drag-to-reorder Fallback Priority List & Usage/Quota Panel | `PUT /api/v1/providers/fallback-order`, `GET /api/v1/providers/usage` | `VALIDATION_ERROR`, `UNAUTHORIZED` |

### 9.2 All 8 PRD User Journeys (`§5` Flows 1–8)

| Flow | Scenario | Endpoint / SSE Sequence |
| :--- | :--- | :--- |
| **Flow 1** | Instant Demo Onboarding (`<60s`) | `POST /auth/session` → `GET /demo` → `POST /workspaces/{id}/conversations` → `POST /conversations/{id}/query` (cached SSE `is_cached_demo: true`) → `GET /documents/{id}/pages/{n}` |
| **Flow 2** | Mixed Upload & Partial Page Recovery | `POST /documents/preflight` → `upload-url`/`commit-upload` or `upload` → `GET /documents/events` (SSE `partial`) → `POST /documents/{id}/retry-failed-pages` → `GET /documents/{id}/pages/{n}` + `original-url` |
| **Flow 3** | Exact Code & Table Lookup (`BRPD-14`) | `POST /conversations/{id}/query` (SSE `citation` w/ `page_numbers[]`) → `GET /documents/{id}/pages/{n}` |
| **Flow 4** | Multi-Doc Cross-Check & Conflict | `POST /conversations/{id}/query` (multi-hop `trace_step`s, `status.referenced_files[]`, `done.conflict_status="update_detected"` + `conflict_summary`) |
| **Flow 5** | Unanswerable Hallucination Trap | `POST /conversations/{id}/query` (`self_grade` → `rewrite` → `done.abstained=true`, `confidence="not_found"`) |
| **Flow 6** | Multi-Turn Follow-Up Context | Sequential `POST /conversations/{id}/query` on same `conversation_id` (`trace_step.step_type="followup_resolve"`) |
| **Flow 7** | Automated Eval Run & Root-Cause Debug | `POST /eval/datasets/{id}/runs` → `GET /eval/runs/{id}` → (if 429) `POST /eval/runs/{id}/resume` → `GET /eval/compare` → `PATCH /eval/results/{id}` |
| **Flow 8** | Zero-Cost Rate-Limit Failover | `POST /conversations/{id}/query` (SSE `failover_toast` + `trace_step.step_type="failover"`) → `GET /providers/usage` |

### 9.3 All 8 PRD Error & Edge-Case Matrix Rows (`§7`) (+ Version Conflict & Vision Limit)

| # | PRD Scenario | Endpoint(s) | Status / SSE Event | Machine Code / Flag | User-Facing Recovery Action |
| :---: | :--- | :--- | :--- | :--- | :--- |
| 1 | Password-protected or corrupted PDF | `POST .../documents/upload` or `commit-upload` | `422` | `ENCRYPTED_OR_CORRUPTED_FILE` | Error badge *"Cannot read encrypted/corrupted file."* Action: *Remove* (S3 object purged immediately). |
| 2 | Blank page inside PDF | `GET .../documents/events`, `GET /documents/{id}/pages` | `200` / SSE `page_progress` | `status: "skipped"`, `extraction_mode: "skipped_blank"` | Logged in page metadata as `Skipped (Blank)`. |
| 3 | Blurry / low-res scanned page | `GET /documents/{id}/pages/{n}`, `POST .../query` | `200` / SSE `citation` + `done` | `low_ocr_confidence: true` (`confidence` capped at `"medium"`) | Yellow badge *"Low OCR Confidence on p.X"* in Source Inspector & Screen 4. |
| 4 | Partial page failure (network hiccup) | `GET .../documents/events`, `POST /documents/{id}/retry-failed-pages` | SSE `doc_status` → `202` | `status: "partial"` | Shows `Partial (29/30)`. Action: **"Retry Failed Pages (1)"**. |
| 5 | Duplicate file uploaded (+ same-filename update) | `POST .../preflight`, `POST .../upload` or `commit-upload` | `200` (`preflight`) / `409` | `DUPLICATE_SKIPPED` (and `VERSION_CONFLICT` w/ `matched_document_id`) | Toast *"Already indexed — skipped to save quota."* (or modal: *Keep as Separate Version* / *Mark as Superseding Update*). |
| 6 | All free providers rate-limited | `POST .../query` (pre-stream or SSE `error`) | `429` + `Retry-After` / SSE `error` | `ALL_PROVIDERS_RATE_LIMITED` (`DEMO_QUOTA_EXHAUSTED` / `DEMO_RATE_LIMITED` on Demo) | Countdown banner *"All active providers are rate-limited. Retry in Xs or add a BYOK key."* |
| 7 | User asks empty / gibberish query (Bengali allowed) | `POST .../query` | `422` | `VALIDATION_ERROR` | Client + server `\p{L}\|\p{N}` check blocks gibberish with *"Please enter a clear question about your documents."* Pure Bengali passes. |
| 8 | User queries an empty workspace | `POST .../query` | `409` | `WORKSPACE_EMPTY` | Prompt card *"Upload at least one document to start querying."* (`0` AI calls made). |
| + | Mixed PDF exceeds `MAX_VISION_PAGES_PER_JOB` | `GET .../documents/events`, `POST /documents/{id}/continue-vision` | SSE `doc_status` / `429` | `status: "pending_vision_limit"` / `VISION_LIMIT_REACHED` | Completed pages index immediately; button **"Continue Vision Parsing (N remaining)"** or BYOK override. |

---

## 10. Explicit v1 Non-Goals & Contract Guardrails (`implementation.md §7`)

- **Excluded PRD v1 Non-Goals (`§7.1`):** (1) Real-time collaborative document editing, (2) Audio/video transcription (`MP3`/`MP4`), (3) Enterprise SSO / multi-tenant org billing, (4) Live web browsing / general internet search, (5) Fine-tuning custom LLMs from scratch.
- **Architectural Contract Guardrails (`§7.2`):**
  - Zero hardcoded model IDs, pricing rates, provider URLs, quota constants, or document counts in `backend/src/` or `frontend/src/`.
  - Never proxy 50 MB uploads through Vercel; always use `presigned_s3` in cloud (`direct_backend` locally).
  - Never serve authenticated PDFs/assets via `302` redirects; always use JSON URL-minting.
  - Never substitute `EventSource` for `fetch` + `ReadableStream` on POST/Bearer SSE endpoints.
  - Never store plaintext BYOK keys in browser `localStorage`, URLs, logs, Decision Traces, or exports.
  - Never mix incompatible embedding spaces; enforce `embedding_profile_id` and `REINDEX_REQUIRED` until atomic blue/green re-index completes.
  - Never commit `gemini-2.5-*` or retired Groq Llama models into default catalogs; run `backend/scripts/verify_catalog.py` live before `P12`/`P18` benchmarks and `P33` cloud cutover.
  - Maintain strict single-layer separation across Track 1 (`P04`–`P19`, Python only) and Track 2 (`P20`–`P29`, Next.js/TS only).
