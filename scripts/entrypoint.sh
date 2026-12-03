#!/usr/bin/env bash
set -euo pipefail

# Apply migrations before serving traffic. Idempotent — safe to run repeatedly.
# migrate_locked waits for the worker if it is migrating too (SYMBAN-5).
echo "[entrypoint] migrate"
python manage.py migrate_locked

# Collect static files into STATIC_ROOT (whitenoise serves them directly, no nginx).
echo "[entrypoint] collectstatic"
python manage.py collectstatic --noinput --clear

# PORT is injected by Railway; 8000 is the local fallback.
PORT="${PORT:-8000}"
WORKERS="${WEB_CONCURRENCY:-2}"

# Postgres connection pool per web process (K84.1, config/settings/base.py).
# Unset = one connection per running request (WEB_MAX_CONCURRENT_REQUESTS,
# core/middleware.py) plus 2 for the board WebSockets' handshake, which
# reads the database outside that limit.
export DB_POOL_MAX_SIZE="${DB_POOL_MAX_SIZE:-$(( ${WEB_MAX_CONCURRENT_REQUESTS:-8} + 2 ))}"

# ASGI (K38): uvicorn workers under gunicorn, so the same process can hold
# WebSocket connections later without a thread per connection. Sync views
# keep working: Django runs each one in a thread of its own. `--threads`
# does not apply to uvicorn workers, so it is gone.
#
# --no-control-socket (K133): gunicorn >= 25.1 opens a control socket for
# `gunicornc` by default, under $XDG_RUNTIME_DIR or $HOME/.gunicorn. The `app`
# user has no HOME (Dockerfile, --no-create-home), so every boot logged
# "Control server error". We never use gunicornc (workers come from
# WEB_CONCURRENCY, restarts from Railway), so the socket stays off.
echo "[entrypoint] gunicorn :$PORT (workers=$WORKERS, uvicorn, db pool=$DB_POOL_MAX_SIZE)"
exec gunicorn config.asgi:application \
    --no-control-socket \
    --worker-class uvicorn_worker.UvicornWorker \
    --bind "0.0.0.0:$PORT" \
    --workers "$WORKERS" \
    --timeout 60 \
    --access-logfile - \
    --error-logfile - \
    --max-requests 1000 \
    --max-requests-jitter 100
