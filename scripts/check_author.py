"""Warn (or, with --strict, fail) when a commit's author email is personal (K447).

The repository is meant to go public, so a commit must not carry the
`user@host.local` address git makes up when `user.email` is unset, nor a
personal or work address. Those domains are not named here (that would
publish them): each machine lists its own in the local git config, outside
the repository and inherited by its worktrees, one value per domain:

    git config --add author-check.refuse <domain>

Without it only `.local` is refused. Set a public address for the repository,
e.g. GitHub's noreply:

    git config user.email '<id>+<login>@users.noreply.github.com'

The pre-commit hook runs with `--strict` (K449) and refuses the commit.

    uv run python scripts/check_author.py [--strict]
"""

from __future__ import annotations

import re
import subprocess
import sys

CONFIG_KEY = "author-check.refuse"

FIX = (
    "  Fix: set a public address for this repository, e.g. GitHub's noreply:\n"
    "    git config user.email '<id>+<login>@users.noreply.github.com'"
)

# `git var GIT_AUTHOR_IDENT` prints "Name <email> 1733241600 -0300".
_EMAIL = re.compile(r"<([^>]*)>")


def author_email(ident: str) -> str:
    match = _EMAIL.search(ident)
    return match.group(1) if match else ""


def refusal(email: str, refused_domains: tuple[str, ...]) -> str | None:
    """Why `email` must not author a commit, or None when it may."""
    lowered = email.strip().lower()
    suffixes = (".local", *(f"@{domain.strip().lstrip('@').lower()}" for domain in refused_domains))
    for suffix in suffixes:
        if lowered.endswith(suffix):
            return f"author email {email!r} ends in {suffix!r}: it would go public with the commit."
    return None


def _ident() -> str:
    return subprocess.run(
        ["git", "var", "GIT_AUTHOR_IDENT"], capture_output=True, text=True, check=True
    ).stdout


class GitConfigError(Exception):
    pass


def _refused_domains() -> tuple[str, ...]:
    result = subprocess.run(
        ["git", "config", "--get-all", CONFIG_KEY], capture_output=True, text=True
    )
    # Exit 1 is "key unset": no domains. Any other failure (a broken config
    # file) must not pass as "nothing refused" (K451).
    if result.returncode not in (0, 1):
        raise GitConfigError(result.stderr.strip())
    return tuple(line for line in result.stdout.splitlines() if line.strip())


def main(argv: list[str]) -> int:
    strict = "--strict" in argv
    try:
        domains = _refused_domains()
    except GitConfigError as error:
        print(f"error: could not read {CONFIG_KEY} from git config: {error}", file=sys.stderr)
        return 2
    reason = refusal(author_email(_ident()), domains)
    if reason is None:
        return 0
    label = "error" if strict else "warning"
    print(f"{label}: {reason}\n{FIX}", file=sys.stderr)
    return 1 if strict else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
