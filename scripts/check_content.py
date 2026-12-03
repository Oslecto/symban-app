"""Refuse committing a file that contains a personal term (K451).

The repository is public, so a committed file must not carry a personal name,
e-mail or domain (K447 put a work domain in a script and only the review
caught it). Those terms are not named here (that would publish them): each
machine lists its own in the local git config, outside the repository and
inherited by its worktrees, one value per term:

    git config --add content-check.refuse <term>

Without it nothing is refused. The comparison ignores case. The message names
the term found and the file, never the rest of the list.

The pre-commit hook passes the staged files:

    uv run python scripts/check_content.py <file>...
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

CONFIG_KEY = "content-check.refuse"

# Already-committed migrations that name a term: migrations are never edited
# after being committed (CLAUDE.md, "Migrations"). Exempt by exact path only.
EXEMPT = frozenset(
    {
        "apps/agents/migrations/0016_revoke_kanban_ia_tokens.py",
        "apps/tasks/migrations/0010_task_key_backfill.py",
    }
)

FIX = (
    "  Fix: remove it or write a fictional placeholder (e.g. example.test); the\n"
    "  real value belongs in local config, outside the repository."
)


class GitConfigError(Exception):
    pass


def findings(text: str, terms: tuple[str, ...]) -> list[tuple[int, str]]:
    """(line number, term) for each term found in `text`, ignoring case."""
    folded = [(term, term.casefold()) for term in terms]
    return [
        (number, term)
        for number, line in enumerate(text.casefold().splitlines(), start=1)
        for term, needle in folded
        if needle in line
    ]


def _refused_terms() -> tuple[str, ...]:
    result = subprocess.run(
        ["git", "config", "--get-all", CONFIG_KEY], capture_output=True, text=True
    )
    # Exit 1 is "key unset": no terms. Any other failure (a broken config
    # file) must not pass as "nothing refused".
    if result.returncode not in (0, 1):
        raise GitConfigError(result.stderr.strip())
    return tuple(line.strip() for line in result.stdout.splitlines() if line.strip())


def main(paths: list[str]) -> int:
    try:
        terms = _refused_terms()
    except GitConfigError as error:
        print(f"error: could not read {CONFIG_KEY} from git config: {error}", file=sys.stderr)
        return 2
    failed = False
    for path in paths:
        if path in EXEMPT:
            continue
        text = Path(path).read_bytes().decode("utf-8", errors="replace")
        for number, term in findings(text, terms):
            failed = True
            print(
                f"error: {path}:{number} contains {term!r}, a term the local git config "
                f"refuses ({CONFIG_KEY}): it would go public with the commit.",
                file=sys.stderr,
            )
    if failed:
        print(FIX, file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
