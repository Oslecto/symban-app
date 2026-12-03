# syntax=docker/dockerfile:1.7
# Production image for kanban.ia. Multi-stage:
#   1. builder: installs deps with uv (no dev deps) and builds the Tailwind CSS.
#   2. runtime: copies only what's needed, runs gunicorn via entrypoint.
#
# Python 3.12 here must match `.python-version` and the CI matrix.

FROM python:3.12-slim AS builder

# uv copied from the official image — pinned version for reproducible builds.
COPY --from=ghcr.io/astral-sh/uv:0.8.24 /uv /usr/local/bin/uv

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install deps WITHOUT the project first so the Docker layer cache helps.
# When only code changes (no edits to pyproject.toml/uv.lock), this layer is reused.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

# Now copy the code and install the project itself.
COPY . .
RUN uv sync --frozen --no-dev

# Tailwind CSS (K90.2): the standalone CLI, pinned by version and sha256 in the
# script, writes core/static/css/tailwind.css; collectstatic (entrypoint) then
# fingerprints it like any static file. The CLI stays in this stage: the
# runtime image gets the CSS, not the binary nor any Node.
RUN python scripts/tailwind.py build && rm -rf .cache


FROM python:3.12-slim AS runtime

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings.prod

WORKDIR /app

# Runtime libs:
#   libpq5 — psycopg
#   tini   — graceful signal handling
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libpq5 \
        tini \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /app /app

# entrypoint runs migrate + collectstatic + gunicorn (web).
# worker.sh runs `manage.py qcluster` (django-q2 worker, separate Railway service).
RUN chmod +x /app/scripts/entrypoint.sh /app/scripts/worker.sh

# Run as an unprivileged user. Code and venv stay root-owned (read-only for the
# process, so a compromised worker cannot rewrite them); the only path the app
# writes to is STATIC_ROOT, filled by collectstatic in the entrypoint. Numeric
# UID so platforms that check runAsNonRoot can verify it.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app/staticfiles \
    && chown app:app /app/staticfiles
USER 10001:10001

# Railway injects PORT at runtime. 8000 is the default for running locally.
EXPOSE 8000

# ENTRYPOINT is just tini for signal handling; the actual command is in CMD so
# Railway's "Custom Start Command" can override it (used by the django-q2 worker
# service to run /app/scripts/worker.sh instead of the web entrypoint).
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/app/scripts/entrypoint.sh"]
