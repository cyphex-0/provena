# Contributing to Provena

Thank you for contributing! This guide covers local setup, code-quality parity with GitHub Actions CI, contract/migration workflows, and pull request expectations.

## Prerequisites

- **Git** (line endings are enforced via `.gitattributes` — LF for source/config, CRLF for `.bat`/`.cmd`)
- **[`uv`](https://docs.astral.sh/uv/)** with **Python 3.12** (pinned in `backend/.python-version`)
- **Node.js `24.x`** and **npm** (pinned in `frontend/package.json` `engines.node`)
- **Docker Desktop** (for PostgreSQL 17 + `pgvector 0.8.7`, container smoke builds, and live E2E tests)
- *(Optional)* **[`pre-commit`](https://pre-commit.com/)** to run local CI-parity hooks automatically

## Quick Local Setup

1. Copy `.env.docker.example` to `.env.docker` (gitignored) and replace every `CHANGE_ME_*` value with generated secrets (never commit `.env.docker`):
   ```bash
   cp .env.docker.example .env.docker
   ```
   Generate secrets with Python inside `backend/`:
   ```bash
   cd backend
   uv sync --frozen
   uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
   uv run python -c "import base64, secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"
   ```
2. Install frontend dependencies (runs `postinstall` to sync `public/pdf.worker.min.mjs`):
   ```bash
   cd ../frontend
   npm ci
   ```
3. Optional — enable local pre-commit hooks:
   ```bash
   pre-commit install
   # Run full manual hooks (mypy, tsc) anytime:
   pre-commit run --hook-stage manual --all-files
   ```

## Quality Gates (1:1 CI Parity)

Run these commands before opening a pull request.

### Backend (`backend/`)

```bash
uv sync --frozen
uv run ruff check src tests seed alembic scripts
uv run ruff format --check src tests seed alembic scripts
uv run mypy src/provena
uv run python scripts/verify_catalog.py
uv run python scripts/export_openapi.py --check
uv run pytest tests/unit tests/contract/test_openapi_snapshot.py -v
```

With PostgreSQL `pgvector/pgvector:0.8.7-pg17` running and `DATABASE_URL_DIRECT` exported:

```bash
uv run alembic upgrade head
uv run alembic check
uv run alembic downgrade base && uv run alembic upgrade head
uv run python seed/seed_demo.py
uv run pytest tests/contract tests/integration -v
```

### Frontend (`frontend/`)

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

> `npm run test:e2e` runs both `src/tests/e2e/track2-contract.spec.ts` and `src/tests/a11y/wcag-audit.spec.ts` against the built standalone Next.js server with mocked API routes (no backend required). Note that `npm run build` must run before `npm run test:e2e`.

### Docker Compose Validation (repo root)

```bash
docker compose --env-file .env.docker.example config -q
docker compose --env-file .env.docker.example -f docker-compose.yml -f docker-compose.memtest.yml config -q
docker compose --project-directory . --env-file .env.docker.example -f docker-compose.yml -f backend/tests/e2e_upstream/docker-compose.e2e.yml config -q
```

## Key Maintenance Rules

- **OpenAPI & TypeScript Client Sync:** Any change to FastAPI routes or Pydantic request/response schemas requires regenerating both:
  1. `cd backend && uv run python scripts/export_openapi.py`
  2. `cd frontend && npm run generate:api`
- **Database Migrations:** Keep migrations strictly reversible. Test `upgrade head` → `downgrade base` → `upgrade head` and `alembic check` before pushing.
- **Environment & Render Blueprint Parity:** All backend `Settings` fields (currently 80) must stay synchronized with `render.yaml`, `.env.docker.example`, and `.env.cloud.example` (`backend/tests/unit/test_render_blueprint.py` enforces this). Keep only the 6 `NEXT_PUBLIC_*` variables in frontend configs.
- **PDF Worker Sync:** `pdfjs-dist` is pinned to match `react-pdf`'s required version. Never bump `pdfjs-dist` independently; run `npm run check:pdf-worker` after any `react-pdf` update.
- **Do Not Modify Vendored Skills:** Leave `.agents/**` out of application PRs unless explicitly updating agent skills.
- **Never Edit Generated Files Manually:** Regenerate `contracts/openapi.snapshot.json`, `frontend/src/lib/api/generated/schema.d.ts`, and `frontend/public/pdf.worker.min.mjs` via their scripts.

## Commit & Pull Request Conventions

- Use [Conventional Commits](https://www.conventionalcommits.org/) matching repository history (`feat(scope): ...`, `fix(scope): ...`, `chore(scope): ...`, `test(scope): ...`, `ci(scope): ...`, `docs(scope): ...`).
- Keep PRs focused and fill out `.github/pull_request_template.md` completely.
- Third-party GitHub Actions in `.github/workflows/` must be pinned to full 40-character commit SHAs with a trailing `# vX.Y.Z` comment.
- Do not commit secrets, `.env` files, or local machine paths. See [SECURITY.md](SECURITY.md) for vulnerability reporting.
