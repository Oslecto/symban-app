## What changes

<!-- 1-3 bullets describing the INTENT, not the diff. -->

## Why

<!-- Context / link to the problem. Delete if obvious from the title. -->

## How to test

- [ ] Manual steps (if it affects UI / user flow)
- [ ] `uv run pytest` (or `-k <test>` for a subset)

## How I proved it

<!-- Mandatory (CLAUDE.md § "TDD and proof"). Facts with output, not intent. -->

- New/changed tests: `apps/<app>/test_x.py::test_y`
- Failure seen before the implementation (one line of output): `AssertionError: assert 200 == 503`
- Commands run and result: `uv run pytest` (N passed), `uv run ruff check .`, `uv run lint-imports`
- What I could NOT verify and why:

## How to revert

<!-- Mandatory (the Dev/Review stop hook checks for it). Short:
     - command: revert this PR (`gh pr revert <N>` or `git revert <merge sha>`);
     - migration: none / reversible (`migrate <app> <previous>`) / irreversible (why);
     - data lost on revert: none / what. -->

## Risks

<!-- Migration? Contract change between layers? Touches prod settings? Perf?
     Delete if trivial. -->

## Checklist

- [ ] Plan linked (issue or first PR of the series)
- [ ] Small and independently reviewable; references its issue (`Part of #N`, or `Closes #N` on the last PR, merged last)
- [ ] Base branch stated (`main`, or the previous slice's branch if it is not merged yet)
- [ ] Code, tests, UI and docs in English (see CLAUDE.md)
- [ ] Tests co-located (next to the source)
- [ ] MCP parity (ADR-001, `docs/adr/001-botfirst.md`): MCP tool added in this PR, use case marked `@user_action("<tool>")` (gate: `apps/mcp/test_parity.py`) / N/A (no user-facing capability)
- [ ] `uv run pre-commit run --all-files` passes
- [ ] If `models.py` changed: migration committed
- [ ] If it affects deploy: `python manage.py check --deploy` reviewed
