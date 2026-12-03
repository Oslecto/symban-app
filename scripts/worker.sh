#!/usr/bin/env bash
set -euo pipefail

# Entrypoint for the django-q2 worker service. The worker deploys
# independently of web, so it cannot assume web already migrated: qcluster
# reads django_q tables at boot and a job would hit a missing table or column.
# migrate_locked takes a Postgres advisory lock, so when web migrates at the
# same moment one waits for the other instead of both applying the same
# migration and one failing on "already exists" (SYMBAN-5).
# Nothing the worker does today resolves static URLs, so collectstatic is not
# needed here; add it back if a job ever renders a template that uses
# `{% static %}` under the manifest storage.
echo "[worker] migrate"
python manage.py migrate_locked

# qcluster forks its worker processes: a connection pool (its threads and
# open sockets) does not survive a fork, so the worker never uses one, even
# when the service shares the web's DB_POOL_MAX_SIZE (config/settings/base.py).
export DB_POOL_MAX_SIZE=0

echo "[worker] qcluster"
exec python manage.py qcluster
