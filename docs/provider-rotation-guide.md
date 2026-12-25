# Provena — Zero-Code Provider, Quota & BYOK KEK Rotation Guide

All model IDs, endpoints, token/TPM limits, embedding dimensions, capability flags, privacy notices, and pricing rates are **externalized** outside application source code. Operate and rotate providers, quotas, privacy toggles, and encryption keys using this guide without modifying `backend/src/` or `frontend/src/`.

---

## 1. Updating `provider_catalog.json`

Edit [../backend/config/provider_catalog.json](../backend/config/provider_catalog.json) (or point `PROVIDER_CATALOG_PATH` to an alternate JSON file) and restart the backend to load changes.

### Top-Level Sections
| Section | Purpose & Key Rules |
| :--- | :--- |
| `providers[]` | Provider `id`, `display_name`, `adapter_kind` (`gemini`, `openai_compat`, `anthropic`, `cloudflare_embed`, `jina`, `cohere`), `base_url`, `models_path`, `auth_header_mode` (`bearer`, `x_goog_api_key`, `x_api_key_anthropic`), `auth_env_var`, `account_id_env_var`, `supports_byok`, `supports_system_key`, `supports_data_collection_deny`, `requires_custom_base_url`, `privacy_tier`, `privacy_notice`. |
| `models[]` | Per-model `provider_id`, `model_id`, `model_kind` (`chat`, `embedding`, `reranker`), `verification_status` (`public_listed`, `account_verified`, `candidate_unverified`), `verified_at` (`YYYY-MM-DD` or `null`), `enabled`, `is_free_tier`, capability flags (`supports_vision`, `supports_tools`, `supports_structured_output`, `supports_thought_signature`, `thinking_param_mode`), token/quota caps (`max_request_tokens`, `tpm_limit`, `rpm_limit`, `rpd_limit`, `tpd_limit`, `max_images_per_request`, `image_token_estimate`), `privacy_tier`, `privacy_notice`. |
| `embedding_profiles[]` | Named vector spaces keyed by unique `space_key` (`native_dims`, `indexed_dims`, `mrl_truncate_to`, `normalization_mode`: `native` or `l2_manual`, `batch_size`, `is_active_default`). |
| `default_routing` | Default `{ provider_id, model_id }` assignments for `vision_parser`, `fast_router`, `final_synthesizer`, `embedding`, `reranker` (`null` = RRF-only fallback), and `eval_judge`. |
| `default_fallbacks` | Ordered fallback arrays for `vision`, `llm`, `fast`, and `embedding` (and `reranker`). |

### Mandatory Safety Rules
- **Banned Slugs:** Never add `gemini-2.5-*` (silent auto-reroute behavior) or retired Groq Meta Llama (`llama-3.1`, `llama-3.3`, `llama-4`, `meta-llama/*`) slugs — the offline catalog gate rejects them automatically.
- **Embedding Dimension Cap & MRL Truncation:** Every enabled `embedding_profiles[]` entry must map `indexed_dims` into `SUPPORTED_INDEXED_EMBEDDING_DIMS` (`[768, 1024, 1536]`; all well under `pgvector`'s `4,000`-dim `halfvec` HNSW cap). Models with larger native dimensions (e.g., `3072` or `4096`) **must** set `mrl_truncate_to` and `normalization_mode` (`l2_manual` when the provider does not auto-normalize truncated vectors).
- **Never Mutate an Existing `space_key` In Place:** Changing an embedding model or dimension in place corrupts cosine similarity. Always add a **new** `space_key`, switch routing, and let Provena enforce `REINDEX_REQUIRED` until an atomic blue/green workspace re-index completes.
- **Keep `verification_status` Honest:** Update `verified_at` and set `account_verified` only after a real account check passes via `verify_catalog.py --strict`.

---

## 2. Updating `pricing_catalog.json`

Keep [../backend/config/pricing_catalog.json](../backend/config/pricing_catalog.json) (or `PRICING_CATALOG_PATH`) aligned with every enabled model in `provider_catalog.json`:

```json
{
  "model_rates": {
    "<provider_id>/<model_id>": {
      "input_per_1m_usd": 0.0,
      "output_per_1m_usd": 0.0,
      "tier": "free",
      "verification_status": "public_listed",
      "verified_at": "2026-12-26"
    }
  },
  "vision_page_rates": {
    "<provider_id>/<model_id>": {
      "per_page_usd": 0.0,
      "tier": "free"
    }
  }
}
```

Free-tier entries remain `0.0` USD; add paid BYOK rates only when tracking estimated spend for paid keys.

---

## 3. Running `backend/scripts/verify_catalog.py`

Run [../backend/scripts/verify_catalog.py](../backend/scripts/verify_catalog.py) after every catalog edit, before live benchmarks, and before cloud cutover:

```bash
cd backend
# Offline schema, banned-slug, dimension, and pricing parity gate (0 network calls):
uv run --frozen python scripts/verify_catalog.py

# Strict live gate (requires configured SYSTEM_* keys for all default_routing providers):
uv run --frozen python scripts/verify_catalog.py --strict --timeout 20
```

Flags:
- `--strict` — Exits `1` if any enabled `default_routing` provider lacks a configured key or fails live verification.
- `--catalog-path <path>` / `--pricing-path <path>` — Validate candidate catalog files before swapping defaults.
- `--timeout <seconds>` — Per-request HTTP timeout (default `10.0`; `20` recommended for slower free-tier `/models` endpoints).

**Built-in Pagination & Embeddings Discovery:** As of commit `3ce7a4e`, the verifier automatically follows Gemini `nextPageToken` pagination (up to `10` pages) and queries OpenRouter's `/api/v1/embeddings/models` alongside `/api/v1/models` so embedding models are never falsely flagged missing. All probes run through `create_ssrf_safe_client` with secret redaction.

---

## 4. Tuning TPM / Quota Caps & Privacy Toggles

### Model-Level Budget Routing (`provider_catalog.json`)
`ModelRouter` checks estimated prompt tokens against `max_request_tokens` and `tpm_limit` **before** dispatch:
- Keep low-TPM fast models (e.g., Groq free-tier `8,000 TPM`) ordered **after** high-context OpenRouter `:free` models (`262K–1M`) inside `default_fallbacks.llm` so heavy multi-doc synthesis never trips predictable TPM errors.
- Set `max_images_per_request` and `image_token_estimate` accurately on preview VL models (e.g., Groq `qwen/qwen3.8-27b`: `3` images/req, `~2,048` tok/img).

### Runtime Environment Quota Knobs
Adjust without touching code (templates in [../.env.docker.example](../.env.docker.example) and [../.env.cloud.example](../.env.cloud.example)):
- **Vision ingestion:** `MAX_TOTAL_PAGES_PER_DOC`, `MAX_VISION_PAGES_PER_JOB`, `VISION_MAX_IMAGE_DIM_PX`, `VISION_RPM_PACING_MS` (default `4500` ms).
- **Demo 7-layer shield:** `DEMO_RATE_LIMIT_SESSION_PER_HOUR`, `DEMO_RATE_LIMIT_IP_PER_HOUR`, `DEMO_GLOBAL_DAILY_QUERIES`, `DEMO_GLOBAL_DAILY_TOKENS`, `DEMO_MAX_CONCURRENT_PER_SESSION`, `DEMO_MAX_CONCURRENT_GLOBAL`, `DEMO_MAX_PROMPT_CHARS`, `DEMO_MAX_HOPS`, `DEMO_MAX_OUTPUT_TOKENS`, `DEMO_CACHE_TTL_SECONDS`.
- **Optional OpenRouter privacy toggle:** Set `OPENROUTER_DATA_COLLECTION_DENY=true` globally via env (or let users toggle it per credential card in Screen 6 `/settings`). This sends OpenRouter's `data_collection: "deny"` preference, which **narrows the eligible `:free` upstream pool** and may increase failover frequency.

> **Free-Tier Privacy Note:** Free tiers (Google AI Studio, OpenRouter `:free`, Groq Free, Cloudflare Workers AI, Jina/Cohere trials) may log or retain prompts for abuse monitoring or improvement. Keep `privacy_notice` accurate in `provider_catalog.json` whenever provider terms change.

---

## 5. Zero-Downtime `BYOK_KEK_KEYS` / `BYOK_ACTIVE_KEK_VERSION` Rotation

### Envelope Architecture
Each row in `provider_credentials` stores a unique 32-byte **DEK** encrypted under `KEK[kek_version]` (`AES-256-GCM`) and the API key encrypted under that **DEK**, with **both** ciphertexts bound to immutable AAD `{owner_type}:{owner_id}:{provider_id}:{kek_version}` (see [../backend/src/provena/core/security.py](../backend/src/provena/core/security.py)).

`ByokKeyring.rewrap_dek_to_active_kek()` rotates old rows **without** generating new DEK bytes or decoding secrets to `str`:
- Decrypts `encrypted_dek` using `KEK[old_version]` + `old_aad` into a zeroed `bytearray`.
- Decrypts `encrypted_secret` using that DEK + `old_aad` into a zeroed `bytearray`.
- Re-wraps the DEK under `KEK[active_version]` + `new_aad` with a **fresh 12-byte `dek_nonce`**.
- Re-authenticates `encrypted_secret` under the same DEK + `new_aad` with a **fresh 12-byte `secret_nonce`** (preventing GCM nonce reuse).

### 5-Step Zero-Downtime Rotation Procedure

**Step 1 — Generate a new 32-byte base64 KEK (Python `secrets`, never `openssl` on Windows):**
```bash
cd backend
uv run --frozen python -c "import base64, secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"
```

**Step 2 — Add the new key to `BYOK_KEK_KEYS` while keeping the old key active (Deploy Phase 1):**
```text
BYOK_KEK_KEYS={"v1":"<EXISTING_V1_B64>","v2":"<NEW_V2_B64>"}
BYOK_ACTIVE_KEK_VERSION=v1
```
All instances now understand both `v1` and `v2` before any `v2` ciphertexts exist.

**Step 3 — Flip `BYOK_ACTIVE_KEK_VERSION` to `v2` (Deploy Phase 2):**
```text
BYOK_KEK_KEYS={"v1":"<EXISTING_V1_B64>","v2":"<NEW_V2_B64>"}
BYOK_ACTIVE_KEK_VERSION=v2
```
All new writes encrypt under `v2`; existing `v1` rows continue decrypting seamlessly.

**Step 4 — Re-wrap existing `v1` rows to `v2` using `rekey_credentials_to_active_kek`:**
> There is no standalone CLI wrapper script yet — [../backend/src/provena/providers/credentials.py](../backend/src/provena/providers/credentials.py) exposes `async def rekey_credentials_to_active_kek(session, *, keyring) -> int`, which **flushes** changes inside the caller's transaction. You **must** call `await session.commit()` to persist the rotation.

Run with full production env (`DATABASE_URL_DIRECT`, `DB_SSL_MODE=require`, `BYOK_KEK_KEYS` containing **both** `v1` and `v2`, `BYOK_ACTIVE_KEK_VERSION=v2`, `BYOK_FINGERPRINT_KEY`) loaded silently in your process environment:

```bash
cd backend
uv run --frozen python -c "
import asyncio
from sqlalchemy import text
from provena.core.config import load_settings
from provena.core.security import ByokKeyring
from provena.db.dsn import get_database_url_direct_from_env, get_db_ssl_mode_from_env
from provena.db.session import create_db_engine, create_session_factory
from provena.providers.credentials import rekey_credentials_to_active_kek

async def main() -> None:
    settings = load_settings()
    keyring = ByokKeyring.from_settings(settings)
    engine = create_db_engine(
        get_database_url_direct_from_env(),
        pool_mode='pgbouncer',
        ssl_mode=get_db_ssl_mode_from_env(),
    )
    factory = create_session_factory(engine)
    try:
        async with factory() as session:
            before = (await session.execute(
                text('SELECT kek_version, COUNT(*) FROM provider_credentials GROUP BY kek_version ORDER BY kek_version')
            )).all()
            print('BEFORE:', before)
            rotated = await rekey_credentials_to_active_kek(session, keyring=keyring)
            await session.commit()
            after = (await session.execute(
                text('SELECT kek_version, COUNT(*) FROM provider_credentials GROUP BY kek_version ORDER BY kek_version')
            )).all()
            print('ROTATED:', rotated, 'AFTER:', after)
    finally:
        await engine.dispose()

asyncio.run(main())
"
```

**Step 5 — Confirm `0` rows remain on `v1`, then retire `v1` (Deploy Phase 3):**
```text
BYOK_KEK_KEYS={"v2":"<NEW_V2_B64>"}
BYOK_ACTIVE_KEK_VERSION=v2
```
Never remove `v1` before confirming `AFTER: [('v2', N)]` (zero `v1` rows) and waiting for any stale Phase 1/2 container replicas to terminate.

### Rotating Other Server Secrets
- **`BYOK_FINGERPRINT_KEY`:** Changing this invalidates `hmac_fingerprint` dedup comparisons across previously stored keys (decryption is unaffected; users see normal masked previews). Rotate only on suspected compromise.
- **`ASSET_URL_SIGNING_KEY` (`STORAGE_BACKEND=local` only):** Rotating immediately invalidates in-flight `?exp=...&sig=...` signed PDF/asset URLs until the client re-mints them (TanStack Query refreshes automatically on `401`/`403`).
- **`INTERNAL_WAKEUP_TOKEN`:** Update Render + any caller/scheduler simultaneously; requests with the old token fail closed (`403`).

---

## 6. Troubleshooting & Rollback
- **Provider stuck cooling down:** Cooldowns persist in `provider_cooldowns` across restarts so flaky endpoints do not burn latency. They expire automatically at `cooldown_until`; inspect via Screen 6 live countdown badges or `SELECT provider_id, model_id, cooldown_until, last_error_code FROM provider_cooldowns;`.
- **`REINDEX_REQUIRED` after embedding change:** Trigger **Re-index Workspace** from Screen 6 (`/settings`) or `POST /api/v1/workspaces/{workspace_id}/reindex` (runs atomic blue/green swap with zero empty-search window).
- **Catalog rollback:** Revert `provider_catalog.json` / `pricing_catalog.json` in Git, re-run `uv run --frozen python scripts/verify_catalog.py`, and redeploy.
- **Zero-leak verification:** Never log raw `BYOK_KEK_KEYS` JSON, `SYSTEM_*` keys, or plaintext credentials — `structlog` redacts known key prefixes (`AIza`, `sk-or-v1-`, `sk-ant-`, `gsk_`, `jina_`, `cfut_`) and registered transient secrets automatically.
