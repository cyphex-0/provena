## Summary

<!-- Describe what changed and why. Link any related issue(s). -->

Fixes #

## Affected Area(s)

- [ ] Backend (`backend/`)
- [ ] Frontend (`frontend/`)
- [ ] Contracts (`contracts/`)
- [ ] Infrastructure / Deployment (`Dockerfile`, `docker-compose*.yml`, `render.yaml`)
- [ ] CI/CD / Security / Governance (`.github/`, root configs)
- [ ] Documentation (`README.md`, `docs/`)

## Contract, Schema & Environment Checklist

- [ ] If FastAPI routes/schemas changed: regenerated `contracts/openapi.snapshot.json` (`uv run python scripts/export_openapi.py`) **and** `frontend/src/lib/api/generated/schema.d.ts` (`npm run generate:api`)
- [ ] If DB models changed: added a reversible Alembic migration and verified `upgrade head` → `downgrade base` → `upgrade head` and `alembic check`
- [ ] If `Settings` or `NEXT_PUBLIC_*` env vars changed: updated `.env.docker.example`, `.env.cloud.example`, and `render.yaml` (`test_render_blueprint.py` passes)
- [ ] If `react-pdf` / `pdfjs-dist` changed: kept `pdfjs-dist` aligned with `react-pdf` and verified `npm run check:pdf-worker`
- [ ] If provider/pricing catalogs changed: ran `uv run python scripts/verify_catalog.py`

## Security Checklist

- [ ] Zero secrets, `.env` files, API keys, DSNs, or local absolute paths committed
- [ ] Preserved BYOK AES-256-GCM envelope/AAD isolation, SSRF-guarded transport, and dual-mode auth/CSRF guards
- [ ] Preserved strict frontend env boundary (only the 6 `NEXT_PUBLIC_*` variables exposed to `frontend/`)
- [ ] No floating `@main`/`@master` GitHub Action refs introduced (full 40-char SHA pinned)

## Local Verification

<!-- Check commands you ran locally (CI enforces these exact checks). -->

- [ ] Backend: `ruff check`, `ruff format --check`, `mypy src/provena`, `verify_catalog.py`, `export_openapi.py --check`, `pytest`
- [ ] Frontend: `check:pdf-worker`, `lint`, `format:check`, `typecheck`, `generate:api` drift check, `npm test`, `npm run build`, `npm run test:e2e`
- [ ] Docker: `docker compose config -q` / image build (if infra changed)
