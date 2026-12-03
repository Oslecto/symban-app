"""Tests for the test-database lock (K348): a pytest run waits while another
run holds its test database, and only that one.

The runs are real `python -m pytest` processes (collect-only, no database is
touched) against a real lock held by another real process. The lock folder is
a temporary one: the run executing these tests holds the real lock of its own
database.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from scripts import db_lock

pytestmark = pytest.mark.unit

ROOT = Path(db_lock.__file__).resolve().parent.parent
PROBE_DB = "symban_k348_probe"


@pytest.fixture
def lock_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SYMBAN_TEST_DB_LOCK_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def holder(lock_dir: Path, tmp_path: Path) -> Iterator[tuple[subprocess.Popen[str], Path]]:
    """Another process holding the lock of PROBE_DB until `release` exists:
    an e2e run on this worktree's database. Yields it and `release`."""
    release = tmp_path / "release"
    code = (
        "import pathlib, time\n"
        "from scripts import db_lock\n"
        f"held = db_lock.acquire({PROBE_DB!r}, print)\n"
        "print('locked', flush=True)\n"
        f"while not pathlib.Path({str(release)!r}).exists():\n"
        "    time.sleep(0.05)\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE, text=True
    )
    assert child.stdout is not None
    assert child.stdout.readline().strip() == "locked"
    yield child, release
    release.touch()
    child.wait(timeout=10)


def _pytest_run(database: str) -> subprocess.Popen[str]:
    """A plain pytest run (collect-only, one in-process worker) whose
    DATABASE_URL names `database`, like `scripts/affected_tests.py` does."""
    env = {**os.environ, "DATABASE_URL": f"postgres://probe@localhost:5432/{database}"}
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "pytest",
            "-n",
            "0",
            "-p",
            "no:cacheprovider",
            "--co",
            "-q",
            "scripts/test_db_lock.py::test_lock_file_name_is_safe",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def test_a_pytest_run_waits_while_another_run_holds_its_database(
    holder: tuple[subprocess.Popen[str], Path],
) -> None:
    _, release = holder
    run = _pytest_run(PROBE_DB)
    try:
        assert run.stdout is not None
        first = run.stdout.readline()
        assert first.startswith(f"Waiting for test database {PROBE_DB!r}"), first
        assert run.poll() is None
    finally:
        release.touch()
    output, _ = run.communicate(timeout=60)
    assert run.returncode == 0, output
    assert "1 test collected" in output


def test_a_pytest_run_on_another_database_does_not_wait(
    holder: tuple[subprocess.Popen[str], Path],
) -> None:
    run = _pytest_run("symban_k348_other")
    output, _ = run.communicate(timeout=60)

    assert run.returncode == 0, output
    assert "Waiting for test database" not in output
    assert "1 test collected" in output


def test_the_run_records_who_holds_the_lock(lock_dir: Path) -> None:
    held = db_lock.acquire(PROBE_DB, print)
    try:
        recorded = db_lock.lock_path(PROBE_DB).read_text()
    finally:
        db_lock.release(held)

    assert recorded.startswith(f"pid {os.getpid()}: ")


def test_lock_file_name_is_safe(lock_dir: Path) -> None:
    assert db_lock.lock_path("a/b c") == lock_dir / "symban-test-db-a_b_c.lock"
