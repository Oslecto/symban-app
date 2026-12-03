# AGENTS.md

Instructions for any AI agent (Claude Code, Codex, Cursor, etc.) working in this repository.

**Read [`CLAUDE.md`](./CLAUDE.md) before writing code.** It is the project's architecture and engineering-discipline contract: layers (`domain` → `usecases` → `gateways` → `models`), test policy (co-located, no mocks by default, TDD with proof), worker, outgoing webhook and MCP tool idempotency, language, migrations and PR workflow.

Summary of what is non-negotiable:

- A test failing for the right reason **before** the implementation; real output in the PR's "How I proved it" section.
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run lint-imports` and `uv run mypy apps core config` green before committing.
- Botfirst ([ADR-001](docs/adr/001-botfirst.md)): anything doable in the UI is doable via MCP. One use case per capability, shared by the view and the MCP tool; a feature PR adds its MCP tool in the same PR. Linking the open issue that adds the tool is a temporary parity exception that holds only until the #28 parity gate lands; after that, the tool ships in the same PR or the use case carries an explicit exemption.
- Never push or merge directly to `main`. Open a PR with `gh pr create`; the Review agent merges it after an approved review and a green local full suite (green CI too once GitHub CI has credits again; see "Workflow" in `CLAUDE.md`).
- Everything in English: code, tests, commits, UI, docs and PR bodies.
