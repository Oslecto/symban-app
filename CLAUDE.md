# CLAUDE.md — Project architecture contract

This file is the contract. Every code change must respect these rules. If a rule needs to be broken in a specific case, that is an architectural decision — discuss it first, document it, and update this file if the rule really should change. Never silence the violation.

## The product (minimal context)

**Symban** is a kanban for coordinating tasks between humans and AI agents: tasks, what each agent is doing, what is blocked waiting on a human, dispatching tasks to agents via outgoing webhooks, and agents reporting back (started / blocked / done, approval requests, comments) by calling MCP tools on `/mcp`. There is **no inbound webhook for agents** (ADR-001); external tools create work only through an Integration (ADR-002). Everything that can run more than once with the same input (worker jobs, outgoing webhook deliveries, MCP tool calls) follows the "Idempotency" section below.

## Botfirst (ADR-001)

Agents are first-class users: **anything a human can do in the UI must be doable via MCP.** Full decision in [`docs/adr/001-botfirst.md`](docs/adr/001-botfirst.md); the only exceptions (UI-only capabilities) are listed in its [Exceptions](docs/adr/001-botfirst.md#exceptions) section. Non-negotiable:

- Every user-facing capability is **one use case** in `apps/<app>/usecases/`. The htmx view and the MCP tool (`apps/mcp/tools/`) are both thin adapters over that same use case — no business logic, no gateways or models in either.
- Agents read and report status only through MCP (`/mcp`); there is no inbound webhook for them (the only inbound webhook is an Integration, ADR-002). Outgoing webhooks exist only to notify agents and dispatch work to them (#26, #27).
- A feature PR is only done when its **MCP tool exists in the same PR** (PR template checkbox "MCP parity"). The use case a view calls carries `@user_action("<tool>")` (`core/user_action.py`); the parity gate (`apps/mcp/test_parity.py`, #28) fails CI when a marked use case has no registered tool or a view calls an unmarked one. The issue-link escape hatch ended with the gate; the only tool-less user actions are the ADR-001 exemptions and the gate's ledger of open decisions, which only shrinks.
- Every state-changing use case receives an **`actor`** (person or agent) and writes the activity entry through a gateway inside the same `transaction.atomic()` as the change. Applies as soon as the actor and activity models exist (#5, #7, #9).
  - Exception (K65, ADR-001): `create_board` and `create_agent` called over MCP by a workspace token without `as_agent` have no actor (`actor=None`). They write no activity entry (#100); the workspace webhook names the credential instead (`change.credential`), and the `event_id` replay is keyed by the token (`ProcessedEvent.workspace_token`).

## Layers (inside each app in `apps/`)

| Folder / file    | Responsibility                                                           | May import from             |
| ---------------- | ------------------------------------------------------------------------ | --------------------------- |
| `domain/`        | Pure rules: dataclasses, value objects, validators, domain exceptions    | (only within `domain`)      |
| `usecases/`      | Orchestrates one user intent: calls domain + gateways                    | `domain`, `gateways`, `core.user_action` (the parity mark) |
| `gateways/`      | Talks to the outside world: ORM, HTTP (webhooks), SMTP, queue            | `domain`, `models`          |
| `models.py`      | Django ORM. No business rules.                                           | (Django)                    |
| `forms.py`       | HTTP input validation                                                    | `domain`                    |
| `views.py`       | HTTP adapter. Thin: parse → usecase → render                             | `usecases`, `domain`, `forms` |
| `worker.py`      | Async queue adapter (django-q). The job-protocol analogue of `views.py`: parse payload → usecase → translate exceptions. | `usecases`, `domain`, `gateways` |

Dependency rules (one direction only): `views`/`forms`/`worker` → `usecases` → `gateways` → `models`. `domain` is a leaf (imports nothing from the app).

Automatic enforcement: `import-linter`, running in pre-commit and CI, validates the contract in `.importlinter`. Layers that do not exist yet in an app are in parentheses in the contract (optional); when you create the module, remove the parentheses.

## Golden rule of the use case

A use case **does not invoke persistence behavior**. In `apps/*/usecases/*.py` files:

- ❌ `Model.objects.anything()`
- ❌ `instance.save()`, `instance.delete()`, `instance.refresh_from_db()`
- ❌ constructing `Model(...)` directly
- ❌ `from apps.*.models import ...` (except under `if TYPE_CHECKING:` for type hints: `.importlinter` uses `exclude_type_checking_imports = True`, so that import does not count as a dependency)
- ✅ reading attributes of an object returned by a gateway (`board.id`, `board.name`)
- ✅ `transaction.atomic()` wrapping gateway calls
- ✅ passing the object to another gateway or returning it to the view

If you feel the urge to do something forbidden: **a gateway is missing**, create the function in the gateway.

## Domain: what goes in and what does NOT

**Goes in:**
- Immutable DTOs (`@dataclass(frozen=True)`) representing intents/results (`BoardData`, `DispatchResult`).
- Value objects with their own invariants (`Slug`, `WebhookUrl`).
- Pure validation functions (`normalize_board_name`).
- Domain exceptions (`InvalidBoardName`, `BoardNameAlreadyTaken`).

**Does NOT go in:**
- A copy of every Django model for symmetry's sake. Create a domain entity *only* when there are real invariants that justify the converter.
- `import django.*`, `import apps.*.models`, `import apps.*.gateways`.
- Any function that does I/O.

## Gateway: patterns

- Functions, not classes. One small function per operation.
- Each gateway encapsulates **one external resource**: `board_gateway.py` (Board ORM), `webhook_gateway.py` (outgoing HTTP), `task_gateway.py` (queue).
- Accepts simple parameters (ids, domain DTOs). Returns an ORM model, a domain DTO or a primitive.
- **Translates** library exceptions into domain exceptions (the gateway catches `IntegrityError` and raises `BoardNameAlreadyTaken`; catches `httpx.HTTPError` and raises `AgentUnreachable`).

## View

- Thin: reads request → builds DTO → calls use case → renders response.
- No business logic. No `Model.objects`. No calculations.
- Domain errors (exceptions) become flash messages or the appropriate HTTP status.

## Tests

**Layout: tests co-located with the source.** For `apps/<app>/X.py`, the test lives in `apps/<app>/test_X.py` (same directory). For `apps/<app>/usecases/Y.py`, in `apps/<app>/usecases/test_Y.py`. No separate `tests/` folder — opening the file means opening its folder.

- **Test helpers at the app root**: `apps/<app>/factories.py` (factory_boy) and `apps/<app>/_<x>_helpers.py` (builders) sit next to `models.py`. They are shared by several tests in the app.
- **`e2e` marker (K278, K367, K380)**: browser tests in `apps/<app>/test_e2e_*.py` (Playwright + `live_server`, `django_db(transaction=True)`; the `page` and `sign_in` fixtures in `apps/conftest.py`). **E2e tests are not added by default** (the owner): only for the main user flows. A visual adjustment (width, spacing, alignment, colour) gets no e2e test; prefer a view test or a `*.test.js`, or none. Within a main flow, a browser test proves only what needs a browser: focus and the keyboard, layout and scrolling, drawing, browser APIs (history, `storage` events, media, iframe sandbox, selection) and the htmx + JS + server wiring of a flow. Everything else goes elsewhere: a JS rule (timings, ranking, keys, state) in a `*.test.js` next to its script (`node --test`); what the server renders or stores in a view test. Rule of thumb: would it pass with the server's HTML alone? View test. Does it fit a pure JS function? `*.test.js`. The rest is e2e. Before adding an e2e test, check that no view test or other e2e test already makes the same assertion. One file per screen or flow, its browser-only parts in as few tests as read clearly. A test runs at 360px; `@pytest.mark.both_widths` adds 1280px, only when it asserts layout that changes with the width. `addopts` has `-m "not e2e"`, so the default run and CI skip them; `uv run python scripts/e2e.py run` runs only them (`pytest -m e2e` under a machine-wide lock, K286: never two e2e runs at once; a failure leaves its trace and screenshot in `test-results/`, path printed). A changed `test_e2e_*.py` or `conftest.py` must pass `uv run python scripts/e2e.py stability`: the e2e tests changed since `origin/main` 5 runs in a row, stop at the first red. Review runs it once, on the commit that goes into `main`; commits do not (K366). The `page` fixture fails a test at teardown on any uncaught JS error (`pageerror`) and prints it (K396): fix the script, never silence the check. A flaky e2e test waits on page state (`expect(...)`, `networkidle`), never on a raised timeout. They test what a person sees, so locate by role, label and text, not by CSS class where a name exists.
- **`unit` vs `integration` marker**:
  - `@pytest.mark.unit` — pure domain (validators, value objects, pure functions). No DB, no mocks. Microseconds.
  - `@pytest.mark.integration` — anything that touches the DB or the framework: usecases, gateways, views, managers. `@pytest.mark.django_db` + real DB. ~20–80 ms each with `--reuse-db`.
- **Filtering**: `uv run pytest -m unit` (fast) vs `uv run pytest -m integration` (with DB).
- **Coverage**: **100% in `domain/` and `usecases/`** (its own CI gate: `coverage report --include='apps/*/domain/*,apps/*/usecases/*' --fail-under=100`); on the aggregate of `apps/` + `core/` (what CI measures with `--cov=apps --cov=core`) the gate is `fail_under=90` in `pyproject.toml`. Raise `fail_under` as the project grows; never lower it.
- **Coverage `omit`** already excludes `test_*.py`, `factories.py`, `_*_helpers.py`, `conftest.py`, `migrations/`, `admin.py`, `apps.py`. We do not measure test files as source.
- A **bug fix** starts with a failing **reproducing test**, then the fix. So does a feature — see "TDD and proof" below.

**Test files that import models** (legitimate: tests need to assert on persisted state) go into `ignore_imports` in `.importlinter` — one line per pair, with the reason stated in review. import-linter does not support real wildcards (only segment substitution), so it is explicit.

### Mock policy (important)

Default = **real test**. Mock = **justified exception**.

- ❌ Do not mock DB gateways in use case tests. Use the test DB — the performance gain from mocks does not make up for the loss of confidence ("the system called the method" ≠ "the system did the right thing").
- ❌ Do not mock `transaction.atomic`, the ORM or models.
- ✅ Mock when the real thing is **expensive, slow, external, unstable or destructive**: third-party HTTP APIs (the agents' endpoints), SMTP, `time.now()`, `random`, webhooks that charge per call.
- ✅ When you mock, mock at the **gateway**, not internal functions. E.g.: in the tests of a use case that dispatches a task to an agent, mock `webhook_gateway.post_dispatch` — that way you test the use case, not the HTTP library.
- If you are inclined to mock a lot, the gateway is probably modeled wrong (too wide, mixing responsibilities) — refactor first.

### TDD and proof

Applies to bug fixes **and** features. Default: the test exists before the code that makes it pass.

- **See the test fail for the right reason before implementing.** Run it and read the failure. It must be the behavior assertion (`AssertionError: assert 404 == 200`, a mismatching `assert_called_once_with`), not `ImportError`, `AttributeError`, a missing fixture or a syntax error. Failing for the wrong reason = the test does not prove anything yet; fix the test first.
- **A test that would pass with the function returning `None` is worthless.** The test must require the specific output or state: `assert result == X`, not `assert result`; `assert_called_once_with(...)`, not `assert_called()`; state re-read from the DB (`refresh_from_db()`, `Model.objects.get(...)`), not "it did not raise". Check question: if I replace the function body with `return None`, does this test turn red?
- A **characterization test** (covering existing behavior after the fact) must prove it bites: break the behavior on purpose (local mutation, never committed), watch the test fail, revert. A green test that was never seen red is decoration.
- **Every PR has a "How I proved it" section** (template in `.github/PULL_REQUEST_TEMPLATE.md`): which tests were written or changed, the failure observed before the implementation (one line of output), which commands you ran (`pytest`, `ruff check`, `lint-imports`) with the result, and what you **could not** verify and why. "I ran the tests" without output does not count.
- **Two failures for the same reason = stop and question the premise.** If the second attempt to make the test pass dies in the same place, the problem is rarely the line of code — it is the understanding: an API that is not what you assumed, a precondition that does not exist, a test asserting the wrong thing, a misread requirement. Before the third attempt, go back to the real code and the requirement; do not keep trying variations of the same guess.
- **Three failures for the same reason = stop and escalate.** The third attempt is the last one: if it fails for the same reason, there is no fourth. See "Attempt limit and escalation" under "Workflow".

## Engineering discipline

General rules that apply across the whole project, in addition to the architecture rules. In order of impact.

### Errors and exceptions

- Raise **typed domain exceptions** (`InvalidBoardName`, `BoardNameAlreadyTaken`, ...). Do not use `Exception("message")` nor return `None`/`False` to signal a business error.
- The view catches domain exceptions and turns them into a flash message / HTTP status.
- ❌ Never `except Exception:` or `except:` without a rethrow or deliberate logging.
- ❌ Never `try: ... except: pass`. If the error is expected, name the exception; if not, let it propagate.
- ❌ Never `# noqa`, `# type: ignore`, `# pragma: no cover` without a comment next to it explaining why.

### Modeling

- No **Django signals** for business rules. Hidden side effects = poison for testability. Everything goes through an explicit use case.
- No **fat models**. A model method that does I/O or business rules goes to `domain/`/`usecases/`/`gateways/`. Models only carry data and relationships.
- No **custom middleware** for business rules. Middleware is for technical cross-cutting concerns (logging, request-id, CORS) and for access checks that only call a use case (sign-in, board reach, K395.4).
- **Do not optimize for hypothetical flexibility** (YAGNI). Three similar lines are better than a premature abstraction. When the fourth one shows up, refactor.

### Idempotency (django-q worker, outgoing webhooks, MCP tool calls)

Everything that runs outside the request/response cycle can execute **more than once with the same input**: the django-q broker redelivers a job whose worker died before the ack (`retry` in `Q_CLUSTER`), the operator requeues a failure (`manage.py failed_jobs --requeue <id>`), an agent repeats an MCP tool call (started / blocked / done, comment, approval request) whose response it did not receive — and may repeat it even after a success. Outgoing dispatch (webhook to the agent) has the same problem on the other side. Rule: **executing N times has the same effect as executing once.**

Patterns to use (do not invent another one):

- **Every side effect has a persisted idempotency key, checked before acting.**
  - *Status compare-and-set*: the gateway does `UPDATE ... WHERE status=<expected>` and returns `False` when another worker already took the job; the use case aborts in that case. Task status transitions (`todo → dispatched → in_progress → blocked/done`) are CAS, never a blind `save()`.
  - *Processed-event record with a unique constraint*: a state-changing MCP tool call from an agent carries an `event_id`; there is a table with a unique constraint on `(agent, event_id)`, written **before** applying the effect, inside `transaction.atomic()`, and `IntegrityError` is treated as "already processed". Never "apply and then record": if the process dies in between, the redelivery duplicates the effect.
  - *Mirror state instead of applying a delta*: when the payload describes a final state ("the task is done"), the handler upserts to that state, not an increment. Redelivering the event produces the same final state.
  - *Keyed outgoing dispatch*: every outgoing webhook carries a unique, persisted `dispatch_id`; an agent that receives the same `dispatch_id` twice must treat it as a duplicate (document this in the webhook contract).
- **An MCP tool call with a side effect that cannot be derived from the current state** (notifying a human, calling another service, enqueueing a dispatch) requires recording the processed `event_id` — a table with a unique constraint, written in the **same transaction** as the effect, checked before acting. It is a new gateway, not an `if` in the tool.
- **The MCP tool result decides whether the agent retries.** Success = call consumed, including duplicates (a replayed `event_id` returns the original result). A tool error marked transient = a failure on our side (DB down, dependency unavailable) and the agent may retry with backoff. A non-transient tool error only for invalid input or a domain rule violation. Never report success for a transient failure: the update is lost for good and local state goes out of sync.
- **Enqueueing inside a transaction = `transaction.on_commit`** (`task_gateway.enqueue_*`). Without it the worker may pick up the job before the commit, or after a rollback, and process a row that does not exist.
- **Job payloads carry ids, not objects.** The worker re-reads the state from the DB (`get_by_id`) and decides from it. A job pointing to a row that is gone is discarded with `logger.warning`; it is not an error.
- **Retry is manual today.** `Q_CLUSTER` has `max_attempts: 1` and `ack_failures: True`: a job that raises is recorded as a failure and is **not** re-executed automatically. Reprocessing happens with `manage.py failed_jobs --requeue <id>` (the admin is off in production, K448) or by enqueueing again, and must be safe under the rules above. The re-raise in `worker.py` files is there so the failure is visible in the task log, not for automatic retry. If `max_attempts` ever changes, the guards above are what prevent duplicated effects.
- **Scheduled jobs (`Schedule`) are idempotent sweeps**: they recompute the target set on every run and rely on the guards above not to duplicate effects.

**An explicit test is mandatory.** Every worker job, every outgoing webhook delivery and every state-changing MCP tool has at least one test that runs **twice with the same input** and checks that the final state and the side effects are those of a single run (one row, one dispatch, one event). Without that test the PR is not ready. Name them `test_idempotent_*` / `test_replay_*` so they are easy to find.

### Clean code

- **Delete dead code.** An unused function gets deleted — git remembers. Do not comment "might need it later".
- **Comments: the why, not the what.** Do not write `# sums the totals` above `total = sum(...)`. Document the odd rule that motivated the calculation.
- **Small functions, one responsibility.** If the name needs an "and" to describe it (`validate_and_save`), it is probably two functions.
- **Absolute imports** (`from apps.boards.usecases import create_board`). No `import *` (except in `settings/`, justified).
- **No clever code.** Prefer the obvious. A 4-line list comprehension with a walrus and a nested ternary is an alarm.

### Language — everything in English

| Where | Language | Examples |
|---|---|---|
| Identifiers, comments, docstrings, exception messages, log/print | **English** | `def normalize_board_name`, `"Board name is required."` |
| Test names | **English** | `test_rejects_blank_names` |
| Commit messages | **English**, imperative | `feat(boards): add Board model` |
| HTML templates, form labels, `verbose_name`, flash messages, e-mails | **English** | `<button>Create board</button>` |
| Project docs (`CLAUDE.md`, `AGENTS.md`, `README.md`, PR template) and PR bodies | **English** | |

The UI is English-only for now: there is no `locale/`, no `gettext`, no `LANGUAGES`. When a second language arrives, UI strings move to `gettext_lazy` with `.po` files.

### Frontend

- Django Templates + Tailwind + htmx. `core/templates/base.html` is the layout; every template **extends** it.
- htmx and the Inter font are served by the app from `core/static/vendor/` (K90.1): byte-for-byte copies, source and sha256 in its `README.md`, checked by `core/test_vendored_assets.py`. Upgrading one means replacing the file and its row together.
- Tailwind is built, not compiled in the browser (K90.2): `scripts/tailwind.py` runs the standalone Tailwind CLI (pinned by version and sha256, no Node) on `tailwind.config.js` (theme colors = the `tokens.css` variables) and writes `core/static/css/tailwind.css`, which is not in git. The Dockerfile builds it before `collectstatic`; `scripts/e2e.py` builds it before the browser tests; locally run `uv run python scripts/tailwind.py watch` beside `runserver` (or `build` once). The build only sees classes written **whole** in a scanned file (templates, non-test `.py`, static `.js`): never build a class name from parts (`"bg-" + state`); map to complete names instead.
- **Mobile-first.** Every screen works at 360px width.
- **Accessible AA.** 4.5:1 contrast, focus always visible, `prefers-reduced-motion` respected.
- No multi-line `{# ... #}` (the pre-commit hook blocks it): use `{% comment %}`.

### Type hints

- Public signatures have type hints.
- `Any` needs a comment explaining it.
- `# type: ignore[code] # reason` — never a bare `# type: ignore`.
- `mypy` runs in pre-commit and CI (`uv run mypy apps core config`) with the django-stubs plugin. Keep it at zero.

### Migrations

- Every model change = a new committed migration. CI runs `makemigrations --check`.
- **Migrations are not edited after being committed.** Made a mistake? Generate a new migration that fixes it. Editing in production is the road to disaster.
- Destructive migrations (drop column, rename) need a two-phase plan: deploy 1 keeps compatibility, deploy 2 drops.
- **A NOT NULL column added to an existing table needs `db_default`** (K281). `default=` alone is Python-only: Django drops the database default right after `ADD COLUMN`, and the previous release, still serving during the deploy, fails its INSERTs. Use `db_default=` as in `apps/workspaces/models.py` (or `null=True`). Gate: `core/test_migrations.py` walks every migration after its baseline and fails on such an `AddField` (exceptions: nullable, primary key, table created in the same migration).

### Performance (without optimizing prematurely)

- In loops over relations: `select_related`/`prefetch_related` to avoid N+1.
- For batches: `bulk_create`/`bulk_update`.
- Before optimizing, **measure**.

### Dependencies

- Every library is debt (CVEs, breaking changes, build, maintenance). Before adding one: does something already exist in Django or the stdlib?
- The lock (`uv.lock`) is always committed. CI fails if `pyproject.toml` and `uv.lock` diverge (`uv lock --locked`).
- Python 3.12 everywhere: `.python-version`, `Dockerfile`, CI. Upgrading is a single change, in all three.

### Obvious security

- `.env` in `.gitignore`. Never commit secrets (`detect-secrets` in pre-commit with an audited baseline).
- SQL: ORM or parameterized queries. **Never** an f-string in SQL.
- An id typed by someone else (query string, form field, delivery key) is parsed with `core.ids.parse_positive_id`, never `raw.isdigit() and int(raw)`: `"²".isdigit()` is True and `int("²")` raises (K192). The `no-unicode-digit-checks` pre-commit hook (`scripts/check_isdigit.py`) refuses `.isdigit()`, `.isdecimal()` and `.isnumeric()` in `apps/` and `core/` unless the same value is checked with `.isascii()` first.
- User input goes through a form before reaching the use case. MCP tool arguments go through explicit schema validation, and the agent is authenticated by its token, before the use case.
- CSRF enabled by default. The `/mcp` endpoint, if it needs `csrf_exempt`, authenticates by token — and documents that next to the decorator.
- Production settings refuse to boot without `SECRET_KEY`, `DATABASE_URL` and an explicit `ALLOWED_HOSTS` (no `*`). CI runs `check --deploy` with `config.settings.prod`.

### Workflow

- **Before committing**: `pytest` + `ruff check` + `lint-imports` green. Pre-commit does this, but confirm.
- Small diffs. Atomic commits, in English, imperative ("add board model", not "added board model").
- Refactors in a separate commit from features. Small steps, always with green tests.
- **Plan first, then split into small PRs.** Before coding an issue, write a short plan (in the issue or the first PR) that splits the work into small PRs, each independently reviewable. Prefer several small PRs over one large PR. Every PR follows every rule in this file and goes to review on its own.
  - **Tests per layer.** Each PR brings the tests "Tests" requires for the layers it touches: `domain/` → `unit`; use case, gateway, view → `integration`. A docs-only or no-behavior-change PR writes `N/A` (with the reason) in "How I proved it".
  - **Base branch.** State the base of each PR: `main` if the previous slice is already merged; otherwise the previous slice's branch, so the diff shows only the new commits.
  - **View and MCP tool together.** A slice that touches a user capability ships its MCP tool in the same PR (ADR-001). Never split the view and the tool into separate PRs: the parity gate fails the view's PR.
  - **Issue reference.** Every PR body references the issue: `Part of #N` on each one, `Closes #N` only on the last, which is also the last to be merged.
- `main` is protected: the pre-push hook blocks direct pushes; everything goes in through a PR (`gh pr create`). Never push or merge to `main` directly.
- **Who merges and deploys (the owner, 09/11/2026; board playbook, `get_playbook` board 1):** the Review agent, after an approved review and a green local full suite (plus `uv run python scripts/e2e.py run`, the e2e suite under the machine's e2e lock) run on the commit that goes into `main`, recorded on the card. The merge goes through `uv run python scripts/merge_pr.py <pr> --tested <commit the suite ran on>` (K228): it fetches, refuses unless `origin/main` merged with the PR head gives exactly the tested tree (main moved, or the head changed, means merge `origin/main` again and prove that commit), then runs `gh pr merge --merge --match-head-commit`. **Batch (K405):** with two or more approved PRs waiting, Review may build one batch commit (`origin/main` merged with each PR in order), run the full suite and both e2e runs once on it, and merge them all with `uv run python scripts/merge_pr.py <pr1> <pr2> ... --tested <batch commit>`: it refuses unless `origin/main` + the PRs in that order give exactly the tested tree (naming the PR whose head changed, or saying main moved), merges each with `--match-head-commit` in order, checking before each merge that main's tree is still main + the PRs merged so far (a merge landing mid-batch stops it; GitHub's short "Base branch was modified" after the previous merge is retried a few times), stops at the first failure printing what already went in, and checks at the end that main's tree is the tested tree. Batch only PRs that are each approved on their own; a red batch suite means split the batch (each PR, or halves) to find the culprit, send that one back, and prove the rest again as a new batch. A batch stopped mid-way (main moved, or a merge failed): what went in stays; prove main as it is now before merging the rest (as a new batch or one by one). A direct `gh pr merge` is refused by the agents' PreToolUse hook. GitHub CI has no credits today, so it is not the gate; when CI has credits again, green CI is required too.
- **Every PR has a "How to revert" section** (template in `.github/PULL_REQUEST_TEMPLATE.md`; the Dev/Review stop hook checks for it): the revert (a PR with `git revert` of the merge, e.g. `gh pr revert <N>`), whether the migration goes back (`migrate <app> <previous>`) or not (then the two-phase plan from "Migrations"), and which data is lost on revert. A docs-only PR says so ("revert the PR; no migration; no data lost").

### Attempt limit and escalation

Nobody retries forever (the owner, 20/11/2026, K280). Applies to Dev, Review and Design.

- **At most 3 fix attempts for the same reason** (the same test, gate, bug or tool error). After the second, attack the premise ("TDD and proof") before the third. If the third fails, stop: set your status to `error` on the card and open a `request_approval` for the owner with the 3 attempts (one line each), the current hypothesis, the premise that may be wrong, and the options with a recommendation. Do not try a fourth time.
- **At most 3 Review → Dev rounds on the same PR.** On the third return, Review does not send it back again: it opens a `request_approval` with the history of the rounds and the options (reduce scope, back to Design, accept with a follow-up card).

### Revert first

When a deploy breaks production, undo before fixing (the owner, 20/11/2026, K280). Review opens a PR with `git revert` of the merge right away (never a push to `main`, never `--no-verify`), runs the full suite, merges it and deploys. Only then investigate and open the fix card. Record the revert and the reason on the original card. This is why every PR carries "How to revert".

### Agent mistakes become rules

Every new process mistake by any agent (a wrong premise, a forgotten worktree/server/database, a forbidden command, a card in the wrong column, an escalation that did not happen), not only code review findings, gets a short **post-mortem** on the card where it happened: what happened, the cause, and which barrier prevents it from happening again (the owner, 20/11/2026, K280).

- The barrier goes in the **lowest layer possible**, in this order: redesign the API or helper so the mistake cannot happen; a type or an `import-linter` contract; a lint rule or pre-commit check; a hook (e.g. the agents' stop hook, `scripts/subagent_stop_check.py`); a test or runtime check; only last, a rule in this file, an agent role or the board playbook.
- The barrier is proposed to the owner with `request_approval` on that card. Once approved, the "Barreira: <erro>" card goes straight to "A fazer" (the approval is the prioritization) and follows the normal flow: one PR, one review.
- A barrier is only done when it fails on the original mistake (Review proves it by reintroducing the mistake in a copy). `# noqa`, `# type: ignore`, a new `.importlinter` exception or a prompt instruction do not count as a barrier; a prompt instruction is only a bridge until the barrier is on `main`.

## Clean code (ub-mode)

Adapted from Uncle Bob's [ub-mode](https://github.com/unclebob/ub-mode/blob/main/SKILL.md). Every change goes through three phases, in order. When a rule already exists in this file, the bullet points to it instead of repeating it.

### 1. First make it work

- A decision lives in one place only. Ship the smallest edit that solves the problem.
- Get the shape of the data (model, DTO, payload) right before writing the logic.
- Do first what helps all the following phases (the gateway, the factory, the test helper).
- TDD in `domain/` and `usecases/`: failing test first, seen failing for the expected reason, smallest change that makes it pass. Details in "TDD and proof". If an honest test is impractical, do not write a bad test; say so in "How I proved it".
- Do not hang a new requirement on the old design. Ask what you would have built if it had existed from the start, and deliver that in parts.
- Attack the premise: when two fixes fail at the same gate ("TDD and proof"), write the shared premise in one sentence and discard it before trying a third fix; the third is the last one before escalating ("Attempt limit and escalation").
- Subtract before adding: remove complexity first.
- Aim at a verifiable end state. A broken intermediate step is only acceptable if it is planned and reversible.
- Build the lever: if the work is not obvious at first sight, automate it with a script. Do one unit by hand, then make the script reproduce it.
- Model the domain so that illegal states cannot exist: value objects, frozen dataclasses, DB constraints. One name per concept (task, agent, dispatch, event) across models, DTOs, URLs and UI. Code that is already clear and local stays as it is.
- Boundaries: validate where data comes in (forms, MCP token + tool-argument schema), trust it inside, keep business rules in pure `domain/` functions. See "Layers" and "Obvious security".
- Types: parse external data once, at the edge; make illegal values unrepresentable; do not silence mypy ("Type hints").
- Shared state: if two writers do not need the same mutable thing, give each its own. If they do, a single writer, guaranteed by the structure (status CAS, unique constraint). Re-runs and crashes midway: see "Idempotency".

### 2. Then make it right

- Fix the root cause: reproduce with a failing test, fix the cause. A guard that only hides the crash is not a fix.
- Work in verifiable units: finish and verify one before starting the next.
- Test behavior, not implementation: call the code the way its user calls it and check what that user sees ("TDD and proof", "Mock policy").
- Complexity gate (ub-mode's crapper): ruff `C90` with `max-complexity = 10` in `pyproject.toml`. Above the limit, break up the function, test it, or both. Never `# noqa: C901`. Consider whether a long `if`/`match` mapping is worth reducing (a dict lookup usually is). Coverage is the other half of CRAP, already gated in "Tests".
- Duplication (ub-mode's dryer, no tool here): one decision in one place. Extract when the same rule shows up twice; similar-looking lines are not duplication (the YAGNI from "Modeling" still applies).
- Mutation testing (ub-mode's mutator): optional and local, never in CI and not a project dependency. Run `mutmut` (for example via `uvx`) on `apps/*/domain/` and `apps/*/usecases/`, cover what is not covered, kill the survivors, delete the dead code they reveal. The manual mutation from "TDD and proof" is the minimum.
- Refactoring: pin the behavior with tests, change the structure, prove the behavior did not change. Separate commit ("Workflow").

### 3. Follow the practice

- Keep a log of every action and why; report it at the end. In a PR, that log is "How I proved it".
- Protect the context window: keep the main thread lean, delegate bulk reading/searching, keep the summary.
- Worktree cleanup: find out what is safe to remove, confirm nothing in use depends on it, then free the disk. Uncommitted work waits for a decision.
- Commit often, in small, ordered commits. Each message says why, what changed and how it was proved.
- **Divergence from ub-mode:** ub-mode ends with "push to the main line". Here that is forbidden: never push or merge to `main`. Push the feature branch and open or update a PR; it only goes in through the merge rule in "Workflow" (Review merges after an approved review and a green local full suite; green CI too once CI has credits again). A revert follows the same path: a `git revert` PR, never a push to `main` ("Revert first").

## Folder structure (summary)

Tests sit next to the source (co-located). Helpers next to `models.py`.

```
apps/
  <app>/
    domain/
      entities.py            # @dataclass(frozen=True) DTOs and value objects
      validators.py          # pure functions
      test_validators.py     # ← co-located test
      exceptions.py
    usecases/
      <verb_noun>.py         # one execute(...) function per file
      test_<verb_noun>.py    # ← co-located test
    gateways/
      <noun>_gateway.py
      test_<noun>_gateway.py # ← co-located test
    models.py
    factories.py             # factory_boy (when present)
    forms.py
    views.py
    test_views.py            # ← view test(s)
    worker.py                # django-q adapter (when present)
    urls.py
    admin.py
    migrations/
core/                        # base.html, static, healthz, home — no business rules
config/                      # settings/{base,dev,prod}.py, urls.py, wsgi.py, asgi.py
scripts/                     # entrypoint.sh (web), worker.sh (qcluster), setup-dev.sh
```

## How to run

```bash
docker compose up -d db                             # Postgres 16 on host port 5434
cp .env.example .env
uv sync
uv run python manage.py migrate
uv run python manage.py runserver
uv run python scripts/tailwind.py watch            # beside runserver: rebuilds the Tailwind CSS on save (`build` once)
uv run pytest                                       # all tests, one worker per core (`-n auto` in pyproject)
uv run pytest -n 0 path/to/test_x.py::test_y        # one test in-process (fast start, `--pdb` works)
uv run pytest -m unit                               # pure domain only
uv run pytest -m integration                        # with DB
uv run python scripts/new_worktree.py K416 feat/k416-x # new worktree + own database + migrate (K416)
uv run python scripts/affected_tests.py             # Dev: the tests of the files the branch changed (K318, K366)
uv run playwright install chromium                  # once per machine, for the e2e tests
uv run python scripts/e2e.py run                    # browser tests only (Playwright, 360px; `both_widths` also 1280px), one e2e run per machine
uv run python scripts/e2e.py stability              # Review: the e2e files changed since origin/main, 5 runs in a row
uv run pytest --cov=apps --cov=core --cov-report=term # coverage (fail_under in pyproject), same as CI
uv run ruff check . && uv run ruff format .         # lint + format
uv run lint-imports                                 # validates layers
uv run mypy apps core config                        # types
uv run pre-commit run --all-files
```

The suite runs in parallel (pytest-xdist, K205): each worker gets its own test database, `test_<db>_gw0`, `test_<db>_gw1`... where `<db>` is the name in `DATABASE_URL`. So:

- **New worktree: `uv run python scripts/new_worktree.py <K> <branch>`** (K416), never by hand. It creates `../kanban-ia-<k>` on a new branch from `origin/main`, copies the main checkout's `.env` changing only the database name to `kanban_<k>`, creates that database and runs `migrate`. It refuses an existing folder, branch or database and touches nothing; without the main checkout's `.env` it stops. Never copy `.env.example` into a worktree: it points at the docker Postgres (port 5434), not this machine's (K413.1).
- **One database name per worktree.** Two worktrees with different `DATABASE_URL` names never share a test database; two runs on the same name would collide, so the second waits (K348: the root `conftest.py` holds a lock per test database for the whole run, `scripts/db_lock.py`), e2e runs included.
- **Waiting for a run:** wait on the PID of your own run (`while kill -0 <pid>; do sleep 10; done`), never on a global `pgrep -f pytest`: other worktrees' suites would hold your wait.
- **Removing a worktree:** drop its test databases too (`test_<db>`, `test_<db>_gw*`): with `--reuse-db` they stay on disk.

**Who runs the full suite (the owner, 13/11/2026; board playbook, `get_playbook` board 1):** once per PR, by Review, on the commit that goes into `main` (the PR head, or the PR merged with the current `origin/main` if `main` moved), and again only if that commit changes, followed by `uv run python scripts/e2e.py run` and `uv run python scripts/e2e.py stability` on the same commit (never a bare `pytest -m e2e`: the script takes the machine's e2e lock; `stability` runs the changed e2e tests 5 times and nothing when none changed, K366). The Dev runs only `uv run python scripts/affected_tests.py` (K318, narrowed in K366, the owner: run only its own files and leave the full run to Review, even if the PR comes back): the tests of the files the branch changes (a changed test file, the co-located `test_x.py` of a changed `x.py`, the tests that name a changed script, `*.test.js` or template), not their importers; green at HEAD, it leaves a marker the Dev's stop hook requires. The lines and branches the branch adds or changes in `apps/*/domain/` and `apps/*/usecases/` must also be covered by those tests, or the run is red naming them (K404; old lines are Review's full suite's); a `_helper.py` with no test of its own runs its sibling importers' co-located tests, and a changed line still uncovered gets one wider run with every test file that names the module. What the importers or the string wiring (settings, parity gate, migrations) would catch is left to Review's full suite, which may send the PR back. Plus `ruff check`, `ruff format --check`, `lint-imports`, `mypy`.

## Canonical examples in the code

Use these as templates when adding features:

- **Use case**: `apps/boards/usecases/create_board.py` — validates via domain, calls the gateway in a transaction, lets domain exceptions propagate.
- **Gateway**: `apps/boards/gateways/board_gateway.py` — small functions, no business rules, encapsulates the ORM and translates `IntegrityError` into a domain exception.
- **Domain (pure)**: `apps/boards/domain/validators.py` — pure functions testable without a DB.
- **Domain test (unit)**: `apps/boards/domain/test_validators.py` — co-located, no mocks, no DB.
- **Use case test (integration, no mocks)**: `apps/boards/usecases/test_create_board.py` — co-located, real DB, checks persisted state.
- **View test (integration)**: `core/test_views.py` — real `Client`, exercises full HTTP (`/healthz`, `/`).
- **Production settings**: `config/settings/test_prod.py` — proves prod refuses to boot without the required env.

## When to break a rule

If you believe a rule above should be broken in a specific case:

1. Pause. Consider whether the problem is not a poorly modeled structure (e.g. a missing gateway).
2. If the violation still makes sense, **discuss** it before implementing.
3. Document the exception (a comment explaining why) and, if it is a recurring pattern, update this file.

Do not use `# noqa`, `# type: ignore` or lint-imports config to hide architectural violations. Suppressed lint without a justifying comment is immediate debt.
