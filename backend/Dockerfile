# syntax=docker/dockerfile:1

FROM python:3.12-slim-bookworm AS builder

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

# Layer-cached runtime dependency install (--frozen --no-dev; zero GPU/CUDA/PyTorch wheels)
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Install provena package non-editably into /app/.venv
COPY src/ ./src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable


FROM python:3.12-slim-bookworm AS runtime

# Minimal WeasyPrint 70.0 libs (Pango/HarfBuzz/Cairo), Noto Sans Bengali (bundled in Debian fonts-noto-core), explicit Latin sans/mono fallback, TLS certs
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    fontconfig \
    fonts-dejavu-core \
    fonts-noto-core \
    libcairo2 \
    libgdk-pixbuf2.0-0 \
    libharfbuzz0b \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libpangoft2-1.0-0 \
    shared-mime-info \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system --gid 10001 provena \
    && useradd --system --uid 10001 --gid provena --no-create-home --home-dir /app --shell /usr/sbin/nologin provena \
    && mkdir -p /data/storage \
    && chown -R provena:provena /data/storage

WORKDIR /app

# Copy built runtime venv only (no uv, pytest, ruff, or mypy in final runtime stage)
COPY --from=builder /app/.venv /app/.venv

# Application files remain root-owned read-only; alembic.ini* auto-copies once P05 creates alembic.ini
COPY pyproject.toml alembic.ini* ./
COPY src/ ./src/
COPY config/ ./config/
COPY alembic/ ./alembic/
COPY seed/ ./seed/

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    XDG_CACHE_HOME=/tmp/.cache \
    PORT=8000 \
    WEB_CONCURRENCY=1

USER provena

EXPOSE 8000

# Strictly single-worker uvicorn under JOB_RUNNER_MODE=inprocess_db (exec preserves SIGTERM to PID 1)
CMD ["sh", "-c", "exec uvicorn provena.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
