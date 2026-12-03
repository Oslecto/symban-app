# Symban

A kanban for coordinating tasks between humans and AI agents: tasks, what each agent is doing, what is blocked waiting on a human, dispatching to agents via outgoing webhooks, and agents reporting back (started / blocked / done, approval requests, comments) through MCP tools on `/mcp`.

> **Renamed from kanban.ia (K116).** The hosted app is https://symban.app and its MCP server `https://symban.app/mcp`. Old `kia_`/`kiao_`/`kior_` tokens no longer work and are revoked: issue a new workspace token (agent tokens included: the Agents page no longer regenerates them, so their clients move to a workspace token) and reconnect OAuth connectors ([docs/mcp.md](docs/mcp.md#connecting)). Webhook receivers read `X-Symban-*` headers ([docs/webhooks.md](docs/webhooks.md#request)).

> **Important:** read [`CLAUDE.md`](./CLAUDE.md) before adding code. It is the project's architecture contract; this README is just the map. AI agents: see [`AGENTS.md`](./AGENTS.md).

## Run it locally

Prerequisites: [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you) and PostgreSQL 16. `docker compose up -d db` starts one (container `kanban-db`, host port 5434), which is what `.env.example` points at.

```bash
cp .env.example .env                             # local values, nothing to change
docker exec kanban-db createdb -U kanban kanban_local   # or `createdb` on your own Postgres
# then set the database name in .env: DATABASE_URL=postgres://kanban:kanban@localhost:5434/kanban_local
uv sync                                          # .venv with Python 3.12 + all dependencies
uv run python manage.py migrate
uv run python manage.py seed_demo                # demo person, "Demo" board, "Demo agent" + MCP token
```

The compose service already creates a database named `kanban`, so `createdb` is only needed for another name. For a worktree, use `uv run python scripts/new_worktree.py <K> <branch>`: it copies this checkout's `.env` with a database of its own, creates it and migrates.

> **Warning:** a `DATABASE_URL` exported in your shell overrides `.env` (variables already in the environment win). If `migrate` or `runserver` hits the wrong database, run `unset DATABASE_URL`.

`seed_demo` prints what it made:

```
Sign in at /login/ with demo@example.com / kanban-demo
Board: /b/1/
Agent: Demo agent
MCP token (shown once, reissued on every run): sym_…
```

It is safe to run again: it keeps one person, one board and one agent, resets the password, and issues a new token (revoking the previous one). It refuses to run unless `DEBUG=True`. Use `--password` to pick another password.

Run the web server (and, optionally, the worker):

```bash
uv run python scripts/tailwind.py watch          # in another terminal: builds the Tailwind CSS, rebuilds on save
uv run python manage.py runserver                # http://localhost:8000/
uv run python manage.py qcluster                 # worker; not needed in dev, see below
```

The pages link `core/static/css/tailwind.css`, built from `tailwind.config.js` and not in git: without `watch` (or one `uv run python scripts/tailwind.py build`) they render unstyled. The first run downloads the Tailwind CLI pinned in `scripts/tailwind.py` (a single binary, no Node) into `.cache/tailwind/` and checks its sha256.

Dev settings run queued jobs (webhook deliveries to agents) inline (`Q_CLUSTER["sync"]` in `config/settings/dev.py`), so `runserver` alone is enough locally. The worker is what production runs (`scripts/worker.sh`).

Open http://localhost:8000/: it redirects to `/login/`. Sign in **by email** (`demo@example.com` / `kanban-demo`) and you land on the Demo board. Health check: http://localhost:8000/healthz.

Point an MCP client at `http://localhost:8000/mcp` with the header `Authorization: Bearer <token>` (the `sym_…` token from `seed_demo`). The token goes only in the header, never in the URL. Claude Code:

```bash
claude mcp add --transport http symban http://localhost:8000/mcp \
  --header "Authorization: Bearer <token>"
claude mcp get symban                            # Status: ✔ Connected
```

Or list the tools with curl:

```bash
curl -s http://localhost:8000/mcp \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

A missing or wrong token gets `401`. Tools, transport and errors: [`docs/mcp.md`](docs/mcp.md).

## Stack

- Python 3.12 · Django 6.1 · PostgreSQL 16
- [uv](https://docs.astral.sh/uv/) for dependencies (`pyproject.toml` + `uv.lock`)
- django-environ (12-factor), gunicorn with uvicorn workers (ASGI) + whitenoise
- Frontend: Django Templates + Tailwind (built by the standalone CLI, `scripts/tailwind.py`) + htmx (vendored)
- Async queue: django-q2 with a Postgres broker (no Redis)
- Live board updates: Django Channels over WebSocket, Redis channel layer when `REDIS_URL` is set (optional; without it open boards poll every 8 s)
- Tests: pytest, pytest-django, pytest-cov, factory_boy; browser (e2e) tests with Playwright (pytest-playwright)
- Lint: ruff, import-linter, mypy, detect-secrets, pre-commit
- Deploy: Railway (Docker), web service + worker service

## Structure

- `apps/<app>/` — each app with `domain/` → `usecases/` → `gateways/` → `models.py` layers (see `CLAUDE.md`):
  - `workspaces` — people and their workspace (one per person for the MVP).
  - `boards` — boards, their templates and columns (including the trigger columns that dispatch to agents).
  - `tasks` — tasks, assignment, archive, comments, approvals and the activity timeline.
  - `agents` — agents, their MCP tokens, webhook URLs and signing secrets, and the processed-event records that make tool calls idempotent.
  - `dispatches` — outgoing webhook deliveries to agents (`worker.py`, run by django-q).
  - `mcp` — the `/mcp` endpoint (JSON-RPC, Bearer token) and its tools in `tools/`, thin adapters over the use cases ([ADR-001](docs/adr/001-botfirst.md)).
- `core/` — `base.html`, static, `/healthz`, home, `/login/` (by email), the `seed_demo` command.
- `config/` — `settings/{base,dev,prod}.py`, `urls.py`, `wsgi.py`/`asgi.py`.
- `scripts/` — `entrypoint.sh` (web: `migrate_locked` + collectstatic + gunicorn with uvicorn workers, ASGI), `worker.sh` (worker: `migrate_locked` + qcluster; the command runs `migrate` under a Postgres advisory lock so the two never migrate at once), `setup-dev.sh` (installs the pre-commit and pre-push hooks; the pre-push one blocks pushes to `main`).
- `docs/` — [`mcp.md`](docs/mcp.md) (connecting agents, tools, errors), [`mcp-parity.md`](docs/mcp-parity.md) (each UI action and its MCP tool, the parity gate and the end-to-end agent scenario), [`adr/`](docs/adr/).

## Using it

### People

There is no sign-up page. Besides `seed_demo`, people are created with `createsuperuser` (passwords change with `changepassword`). `/login/` signs in by email, so give the user one:

```bash
uv run python manage.py createsuperuser --username admin --email admin@example.com
```

The admin (http://localhost:8000/admin/) still signs in by username. It is on in the dev settings and off in production unless `DJANGO_ADMIN_ENABLED=true` (K448); failed django-q jobs are listed and requeued with `manage.py failed_jobs` (`--requeue <id>`). A person's workspace is created on their first request.

### Boards

`/` is the public site (signed in, **Go to your boards**); `/boards/` opens your last board (or the first one); without boards it offers **+ New board**: a name and a template (Prospecting, Dev, Marketing, Activities or Blank), which only decides the starting columns. The board switcher (the board name, top left) has **+ New board** and **Board settings**: the board's name and links to its playbook, its agents and roles, and its integrations.

### Agents and their MCP token

Open **Agents** from the avatar menu (top right), or http://localhost:8000/agents/. Create an agent with a name and a color; its card then shows, once, the MCP URL (`http://localhost:8000/mcp`) and the header to send (`Authorization: Bearer sym_…`). Copy the token now: afterwards only its prefix remains, and **Regenerate token** issues a new one. Managing tokens and webhooks is UI-only: an agent cannot do it through MCP ([ADR-001, Exceptions](docs/adr/001-botfirst.md#exceptions)). An agent may create agents through MCP (`create_agent`); they start with no token and no webhook.

The same page has **Workspace MCP tokens** (optional, one per MCP connection) and the **Workspace webhook** (optional, off by default: one manager agent receives the workspace's events and routes them; see [docs/webhooks.md](docs/webhooks.md#workspace-webhook-opt-in-payload-version-2)). Upgrading an existing setup: [docs/releases/k31.md](docs/releases/k31.md).

### MCP tools

`tools/list` returns 67 tools, among them: who the agent is and who is in the workspace (`whoami`, `list_people`, `list_agents`, `create_agent`); boards and templates (`list_boards`, `get_board`, `get_board_version`, `list_board_templates`, `create_board`, `update_board`); columns (`add_column`, `rename_column`, `reorder_columns`, `remove_column`, `set_column_trigger`); tasks (`list_tasks`, `get_task`, `create_task`, `update_task`, `set_checklist_item`, `move_tasks`, `transition_task`, `assign_task`, `unassign_task`, `archive_tasks`, `unarchive_task`, `set_agent_status`); the timeline and comments (`list_activity`, `add_comment`); webhook deliveries (`list_deliveries`); and approvals (`request_approval`, `get_approval_request`, `approve`, `reply`, `list_waiting`). The registry is `apps/mcp/tools/registry.py`. Every write requires `as_agent`, the id of the agent it acts as (any token only grants access to the workspace); reads take none ([docs/mcp.md](docs/mcp.md#acting-as-an-agent-as_agent-k312)).

## Checks (the same as CI)

```bash
./scripts/setup-dev.sh                           # once: pre-commit + pre-push hooks
uv run ruff check . && uv run ruff format --check .
uv run lint-imports
uv run mypy apps core config
uv run python manage.py makemigrations --check --dry-run
uv run pytest --cov=apps --cov=core --cov-report=term
uv run pre-commit run --all-files
```

`pytest` runs one worker per CPU core (pytest-xdist, `-n auto --dist worksteal` in `pyproject.toml`), each with its own test database (`test_<db>_gw0`, ...). Use `-n 0` to run a single test in-process. Notes on worktrees, and on who runs the full suite (once per PR, by Review), in [CLAUDE.md](CLAUDE.md#how-to-run).

### Browser (e2e) tests

Playwright drives headless Chromium against pytest-django's `live_server`, at 360px (1280px too for a test marked `both_widths`, K367). They carry the `e2e` marker and stay out of the default run (`-m "not e2e"` in `addopts`), so `uv run pytest` and CI never start a browser.

```bash
uv run playwright install chromium               # once per machine (~150 MB, ~/Library/Caches/ms-playwright on macOS)
uv run python scripts/e2e.py run                 # only the browser tests, one e2e run per machine (K286)
uv run python scripts/e2e.py run -n 0 -k onboarding  # extra arguments go to pytest
uv run pytest -m e2e --headed -n 0 -k onboarding     # watch one run in a visible browser
```

`scripts/e2e.py run` builds the Tailwind CSS, then runs `pytest -m e2e` under a machine-wide lock (a file in `$TMPDIR`): a second e2e run waits for the first, so two browser runs never starve each other's live server. Full suites do not take the lock. A failed e2e test always leaves its Playwright trace and a screenshot in `test-results/` (`--tracing retain-on-failure --screenshot only-on-failure` in `addopts`); the script prints the paths, and `uv run playwright show-trace <trace.zip>` opens one. Review runs `uv run python scripts/e2e.py run` right after the full suite, on the same commit, before every merge ([docs/board-process.md](docs/board-process.md)).

Review also runs `uv run python scripts/e2e.py stability` on that commit (K366): the e2e tests changed since `origin/main` (all of them when a `conftest.py` changed) 5 times in a row under the same lock, after waiting up to 15 min for the load average to drop below the core count. It stops at the first red run; with no e2e file changed it runs nothing. `--runs N` and `--base REF` change the defaults, and explicit files replace the diff. Commits never start it. A test that fails only sometimes waits on time: make it wait for page state (`expect(...)`, `wait_for_load_state("networkidle")`), never raise the timeout.

## Production image

```bash
docker build -t kanban-ia .
docker run --rm -p 8000:8000 \
  -e SECRET_KEY=... -e ALLOWED_HOSTS=localhost \
  -e DATABASE_URL=postgres://kanban:kanban@host.docker.internal:5434/kanban \
  kanban-ia
```

The worker uses the same image with `/app/scripts/worker.sh` as its command (`railway.worker.toml`). The build stage runs `scripts/tailwind.py build`, so the image carries the Tailwind CSS (fingerprinted by `collectstatic` like every static file) but not the CLI.
