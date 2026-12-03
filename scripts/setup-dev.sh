#!/usr/bin/env bash
# Dev machine setup — run once after cloning the repo.
# Idempotent: re-running has no side effects.

set -euo pipefail

echo "→ installing pre-commit hooks (ruff, detect-secrets, import-linter, mypy)"
uv run pre-commit install --hook-type pre-commit

echo "→ installing pre-push hook (blocks direct push to main)"
uv run pre-commit install --hook-type pre-push

echo "→ building the Tailwind CSS (downloads the pinned Tailwind CLI once)"
uv run python scripts/tailwind.py build

echo
echo "✅ Setup complete."
echo "   - While developing, run \`uv run python scripts/tailwind.py watch\` beside runserver."
echo "   - Direct push to 'main' is blocked by the pre-push hook."
echo "   - Use feature branches + PR (gh pr create --fill)."
