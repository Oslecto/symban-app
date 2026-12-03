"""Tests for scripts/new_worktree.py (K416).

Real git (a bare `origin` and a main checkout in a temporary folder) and the
real Postgres server of this run's settings: each test gets a throwaway
database name and drops it at the end. Only `migrate` is replaced: the
temporary repo has no Django project, and the real one is proved by running
the script on this repo (PR "How I proved it").
"""

from __future__ import annotations

import secrets
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import psycopg
import pytest
from django.conf import settings
from psycopg import sql

from scripts import new_worktree

pytestmark = pytest.mark.integration

ENV_REST = "SECRET_KEY=dev-only\nDEBUG=True\n"


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _server_url() -> str:
    """This run's Postgres server, on its maintenance database `postgres`
    (always there): the "main checkout" database the script connects to."""
    db = settings.DATABASES["default"]
    auth = quote(db["USER"], safe="")
    if db["PASSWORD"]:
        auth += ":" + quote(db["PASSWORD"], safe="")
    return f"postgres://{auth}@{db['HOST'] or 'localhost'}:{db['PORT'] or 5432}/postgres"


def _database_exists(name: str) -> bool:
    with psycopg.connect(_server_url()) as conn:
        return (
            conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
            is not None
        )


@dataclass
class Repo:
    main: Path
    key: str
    database: str
    migrated: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def worktree(self) -> Path:
        return self.main.parent / f"kanban-ia-{self.key.lower().replace('.', '-')}"

    def migrate(self, worktree: Path) -> None:
        self.migrated.append((worktree, (worktree / ".env").read_text()))

    def run(self, branch: str = "feat/probe", cwd: Path | None = None) -> int:
        return new_worktree.main([self.key, branch], cwd=cwd or self.main, migrate=self.migrate)

    def branch_exists(self, branch: str) -> bool:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=self.main
        )
        return result.returncode == 0


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[Repo]:
    """origin with one commit on main, its clone `kanban-ia` with a .env whose
    DATABASE_URL is this run's server, and a unique card key."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    main = tmp_path / "kanban-ia"
    _git(tmp_path, "clone", "-q", str(origin), str(main))
    _git(main, "config", "user.email", "dev@example.com")
    _git(main, "config", "user.name", "Dev")
    (main / "app.py").write_text("app = 1\n")
    _git(main, "add", "app.py")
    _git(main, "commit", "-q", "-m", "first")
    _git(main, "push", "-q", "origin", "HEAD:main")
    (main / ".env").write_text(f"{ENV_REST}DATABASE_URL={_server_url()}\nREDIS_URL=redis://x\n")
    digits = str(secrets.randbelow(10**9))
    key = f"K{digits}"
    database = f"postgres_k{digits}"
    repo = Repo(main, key, database)
    yield repo
    # repo.database, not database: a test may change the key and so the name.
    with psycopg.connect(_server_url(), autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(repo.database)))


def test_creates_the_worktree_from_origin_main_with_its_own_database(repo: Repo) -> None:
    origin_main = _git(repo.main, "rev-parse", "HEAD")
    # The main checkout's local main is ahead of origin: the worktree must not get it.
    (repo.main / "local.py").write_text("local = 1\n")
    _git(repo.main, "add", "local.py")
    _git(repo.main, "commit", "-q", "-m", "local only")

    assert repo.run("feat/probe") == 0

    assert _git(repo.worktree, "rev-parse", "HEAD") == origin_main
    assert _git(repo.worktree, "branch", "--show-current") == "feat/probe"
    expected_url = _server_url().removesuffix("/postgres") + f"/{repo.database}"
    expected_env = f"{ENV_REST}DATABASE_URL={expected_url}\nREDIS_URL=redis://x\n"
    assert (repo.worktree / ".env").read_text() == expected_env
    assert _database_exists(repo.database)
    assert repo.migrated == [(repo.worktree, expected_env)]


def test_works_from_inside_another_worktree(repo: Repo) -> None:
    other = repo.main.parent / "kanban-ia-other"
    _git(repo.main, "worktree", "add", "-q", "-b", "other", str(other), "origin/main")

    assert repo.run(cwd=other) == 0

    assert (repo.worktree / ".env").is_file()
    assert _database_exists(repo.database)


def test_a_dotted_key_names_the_folder_with_a_dash_and_the_database_with_an_underscore(
    repo: Repo,
) -> None:
    repo.key += ".2"
    repo.database += "_2"

    assert repo.run() == 0

    assert repo.worktree.name.endswith(f"{repo.key[1:-2]}-2")
    assert repo.worktree.is_dir()
    assert _database_exists(repo.database)


def test_never_prints_the_password(repo: Repo, capsys: pytest.CaptureFixture[str]) -> None:
    password = settings.DATABASES["default"]["PASSWORD"]
    assert password, "the run's DATABASE_URL has no password to hide"

    assert repo.run() == 0

    out = capsys.readouterr()
    assert repo.database in out.out
    # The password may be a common word (`kanban`): look for it as the URL holds it.
    assert f":{quote(password, safe='')}@" not in out.out + out.err


def _assert_untouched(repo: Repo, branch: str = "feat/probe") -> None:
    assert not repo.branch_exists(branch)
    assert not _database_exists(repo.database)
    assert repo.migrated == []


def test_refuses_without_the_main_checkout_env_and_ignores_env_example(
    repo: Repo, capsys: pytest.CaptureFixture[str]
) -> None:
    env = (repo.main / ".env").read_text()
    (repo.main / ".env").unlink()
    (repo.main / ".env.example").write_text(env)

    assert repo.run() == 1

    assert ".env does not exist" in capsys.readouterr().err
    assert not repo.worktree.exists()
    _assert_untouched(repo)


def test_refuses_an_existing_worktree_folder(
    repo: Repo, capsys: pytest.CaptureFixture[str]
) -> None:
    repo.worktree.mkdir()
    (repo.worktree / "mine.txt").write_text("keep\n")

    assert repo.run() == 1

    assert "already exists" in capsys.readouterr().err
    assert [p.name for p in repo.worktree.iterdir()] == ["mine.txt"]
    _assert_untouched(repo)


def test_refuses_an_existing_branch(repo: Repo, capsys: pytest.CaptureFixture[str]) -> None:
    _git(repo.main, "branch", "feat/taken")

    assert repo.run("feat/taken") == 1

    assert "Branch 'feat/taken' already exists" in capsys.readouterr().err
    assert not repo.worktree.exists()
    assert not _database_exists(repo.database)
    assert repo.migrated == []


def test_refuses_an_existing_database_and_keeps_it(
    repo: Repo, capsys: pytest.CaptureFixture[str]
) -> None:
    with psycopg.connect(_server_url(), autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(repo.database)))

    assert repo.run() == 1

    assert f"Database {repo.database!r} already exists" in capsys.readouterr().err
    assert _database_exists(repo.database)
    assert not repo.worktree.exists()
    assert not repo.branch_exists("feat/probe")
    assert repo.migrated == []


def test_refuses_an_unreachable_server_without_touching_anything(
    repo: Repo, capsys: pytest.CaptureFixture[str]
) -> None:
    # The K413.1 mistake: the docker port of .env.example, where nothing listens.
    env = (repo.main / ".env").read_text()
    url = _server_url()
    port = url.rsplit(":", 1)[1].split("/")[0]
    (repo.main / ".env").write_text(env.replace(f":{port}/", ":1/"))

    assert repo.run() == 1

    assert "Cannot reach the database server" in capsys.readouterr().err
    assert not repo.worktree.exists()
    assert not repo.branch_exists("feat/probe")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("key", "slug"), [("K416", "k416"), ("k413.1", "k413-1"), (" K323-2 ", "k323-2")]
)
def test_card_slug(key: str, slug: str) -> None:
    assert new_worktree.card_slug(key) == slug


@pytest.mark.unit
@pytest.mark.parametrize("key", ["416", "K", "K4a", "../K1"])
def test_card_slug_refuses_what_is_not_a_card_key(key: str) -> None:
    with pytest.raises(new_worktree.Refused, match="not a card key"):
        new_worktree.card_slug(key)


@pytest.mark.unit
def test_rename_database_keeps_the_credentials_byte_for_byte() -> None:
    # A made-up password with escaped characters, not a credential.
    url = "postgres://u%40x:p%2Fa%3Ass@db.local:6543/kanban?sslmode=require"  # pragma: allowlist secret

    assert (
        new_worktree.rename_database(url, "k413-1")
        == (
            "postgres://u%40x:p%2Fa%3Ass@db.local:6543/kanban_k413_1?sslmode=require",  # pragma: allowlist secret
            "kanban_k413_1",
        )
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "url", ["sqlite:///db.sqlite3", "postgres://u@h:5432/", '"postgres://u@h/kanban"']
)
def test_rename_database_refuses_what_is_not_a_postgres_database_url(url: str) -> None:
    with pytest.raises(new_worktree.Refused, match="not a postgres"):
        new_worktree.rename_database(url, "k1")
