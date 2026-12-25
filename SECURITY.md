# Security Policy

## Supported Versions

Security fixes are applied to the active default branch and latest tagged release:

| Version / Branch | Supported |
| :--- | :--- |
| `main` | Yes |
| Latest `v*.*.*` release | Yes |
| Older tags / commits | No |

## Reporting a Vulnerability

**Do not open a public GitHub issue for security vulnerabilities.**

Please report vulnerabilities privately using **GitHub Private Vulnerability Reporting**:

1. Open [Security Advisories → Report a vulnerability](https://github.com/cyphex-0/provena/security/advisories/new).
2. Include:
   - Affected component (`backend/`, `frontend/`, `contracts/`, `render.yaml`, or workflows)
   - Reproduction steps or proof of concept (using **redacted** or synthetic credentials only)
   - Impact assessment and suggested remediation (if known)

Expect an initial acknowledgment within **3 business days** and a triage status update within **7 business days**. Once a fix is prepared, we will coordinate disclosure timing and credit (if desired).

## Security Architecture Highlights

Provena implements defense-in-depth controls that security reports are especially welcome to audit:

- **BYOK Envelope Encryption:** User API keys use AES-256-GCM envelope encryption with per-record DEKs, injective AAD (`{owner_type}:{owner_id}:{provider_id}:{kek_version}`), and explicit KEK rotation (`backend/src/provena/providers/credentials.py`, `backend/src/provena/core/security.py`).
- **SSRF & Endpoint Defense:** Outbound provider/custom endpoint calls use DNS-pinned `SSRFGuardedTransport` blocking private, loopback, link-local, metadata, and mapped IPv6 targets plus redirects (`backend/src/provena/core/http_client.py`).
- **Auth, CSRF & CSP:** Dual-mode `cookie`/`bearer` session transport with exact-origin CORS, Argon2id hashing, optional fail-closed Cloudflare Turnstile, and per-request nonce CSP in `frontend/src/proxy.ts`.
- **Upload & PDF Isolation:** Disk-backed streaming upload validation, magic-byte sniffing, and subprocess-isolated PDF parsing/WeasyPrint export (`backend/src/provena/ingestion/`, `backend/src/provena/export/`).
- **Secret Redaction & Env Boundaries:** Redacting `structlog` processors scrub registered secrets from logs and error envelopes. The frontend receives strictly the 6 `NEXT_PUBLIC_*` public configuration variables.

## Out of Scope / Test-Only Configurations

- `backend/tests/e2e_upstream/docker-compose.e2e.yml` intentionally sets `ALLOW_PRIVATE_CUSTOM_ENDPOINTS=true`, `ALLOW_HTTP_CUSTOM_ENDPOINTS=true`, and synthetic `e2e-mock-*` tokens for isolated local mock-upstream E2E testing. It is never used in production (`render.yaml` enforces `false` for both flags).
- `backend/scripts/export_openapi.py` intentionally constructs offline, zeroed non-secret dummy settings solely for deterministic OpenAPI export.
- Local `.env.docker`, `backend/.env.render`, and `frontend/.env.vercel` files are gitignored and never distributed.
