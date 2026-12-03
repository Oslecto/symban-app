"""Create a worktree for a card, with its own database, ready to test (K416).

    uv run python scripts/new_worktree.py <K> <branch>
    uv run python scripts/new_worktree.py K416 feat/k416-new-worktree-script

From any checkout of the repo, it:

1. creates the worktree `<main checkout>-<k>` next to the main checkout (K416
   -> `../kanban-ia-k416`, K413.1 -> `../kanban-ia-k413-1`) on a new branch from
   a fresh `origin/main`;
2. copies the main checkout's `.env`, changing only the database name in
   `DATABASE_URL` to `<main database>_<k>` (`kanban_k416`);
3. creates that database on the same server and runs `migrate` in the worktree.

Why (K413.1 post-mortem): a worktree set up by hand from `.env.example` points
at the docker Postgres (port 5434); the tests could not connect and the agent
started a VM this machine does not use. The main checkout's `.env` is the
machine's truth, so it is the only source: without it the script stops, it
never falls back to `.env.example`.

It checks everything before touching anything: an existing worktree folder,
branch or database is refused and left as it is. The password in
`DATABASE_URL` is never printed.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql

KEY = re.compile(r"^k\d+(?:[.-]\d+)*$")
URL_LINE = re.compile(r"^DATABASE_URL=(.*)$", re.MULTILINE)
Migrate = Callable[[Path], None]


class Refused(Exception):
    """A precondition failed; nothing was created."""


@dataclass(frozen=True)
class Plan:
    main: Path
    worktree: Path
    branch: str
    env_text: str
    server_url: str  # the main checkout's DATABASE_URL: connects to create the new one
    database: str


def card_slug(key: str) -> str:
    """K416 -> k416, K413.1 -> k413-1 (the existing worktree names)."""
    slug = key.strip().lower()
    if not KEY.match(slug):
        raise Refused(f"{key!r} is not a card key: use K<number>, e.g. K416 or K413.1.")
    return slug.replace(".", "-")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def main_checkout(cwd: Path) -> Path:
    """The main checkout: the folder of the repo's common git dir, so this
    works from inside any worktree too."""
    result = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if result.returncode != 0:
        raise Refused(f"{cwd} is not inside a git checkout of the repo.")
    return Path(result.stdout.strip()).parent


def rename_database(url: str, suffix: str) -> tuple[str, str]:
    """(new url, new database): only the path changes, so the
    user, password, host, port and query stay byte for byte."""
    parts = urlsplit(url)
    old = parts.path.lstrip("/")
    if not parts.scheme.startswith("postgres") or not old or "/" in old:
        raise Refused(
            "DATABASE_URL in the main checkout's .env is not a postgres://.../<database> URL; "
            "fix it there first."
        )
    new = f"{old}_{suffix.replace('-', '_')}"
    return urlunsplit(parts._replace(path=f"/{new}")), new


def _database_exists(server_url: str, database: str) -> bool:
    with psycopg.connect(server_url) as conn:
        row = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,)).fetchone()
    return row is not None


def plan(cwd: Path, key: str, branch: str) -> Plan:
    slug = card_slug(key)
    main = main_checkout(cwd)
    env_file = main / ".env"
    if not env_file.is_file():
        raise Refused(
            f"{env_file} does not exist. The new worktree copies the main checkout's .env "
            "(this machine's database and keys), never .env.example. Create it first: "
            "README.md, 'Running locally'."
        )
    env_text = env_file.read_text()
    found = URL_LINE.findall(env_text)
    if len(found) != 1:
        raise Refused(f"{env_file} must have exactly one DATABASE_URL= line; it has {len(found)}.")
    server_url = found[0].strip()
    new_url, database = rename_database(server_url, slug)
    worktree = main.parent / f"{main.name}-{slug}"
    if worktree.exists():
        raise Refused(f"{worktree} already exists; nothing was changed.")
    if _git(main, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
        raise Refused(f"Branch {branch!r} already exists; nothing was changed.")
    if _git(main, "check-ref-format", "--branch", branch).returncode != 0:
        raise Refused(f"{branch!r} is not a valid branch name.")
    try:
        taken = _database_exists(server_url, database)
    except psycopg.OperationalError as error:
        raise Refused(
            f"Cannot reach the database server of the main checkout's .env ({error}). "
            "Start the Postgres this machine uses; do not point the worktree elsewhere."
        ) from error
    if taken:
        raise Refused(f"Database {database!r} already exists; nothing was changed.")
    new_env = URL_LINE.sub(lambda _: f"DATABASE_URL={new_url}", env_text)
    return Plan(main, worktree, branch, new_env, server_url, database)


def create(p: Plan, migrate: Migrate) -> None:
    for args in (
        ("fetch", "--quiet", "origin", "main"),
        ("worktree", "add", "--quiet", "-b", p.branch, str(p.worktree), "origin/main"),
    ):
        result = _git(p.main, *args)
        if result.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed:\n{result.stderr}")
    (p.worktree / ".env").write_text(p.env_text)
    with psycopg.connect(p.server_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(p.database)))
    migrate(p.worktree)


def run_migrate(worktree: Path) -> None:
    # A DATABASE_URL in the shell would win over the worktree's .env (README).
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "VIRTUAL_ENV")}
    subprocess.run(
        ["uv", "run", "python", "manage.py", "migrate"], cwd=worktree, env=env, check=True
    )


def main(
    argv: list[str] | None = None, cwd: Path | None = None, migrate: Migrate = run_migrate
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("key", help="the card, e.g. K416 or K413.1")
    parser.add_argument("branch", help="the new branch, e.g. feat/k416-new-worktree-script")
    args = parser.parse_args(argv)
    try:
        p = plan(cwd or Path.cwd(), args.key, args.branch)
    except Refused as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    create(p, migrate)
    print(
        f"Worktree {p.worktree} on {p.branch} (from origin/main), database {p.database!r}, migrated."
    )
    print(f"Next: cd {p.worktree}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
