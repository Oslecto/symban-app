"""One pytest run per test database at a time (K348).

pytest-django names the test databases after `DATABASE_URL`: `test_<db>`,
`test_<db>_gw0`, `test_<db>_gw1`... Two runs on the same name (the e2e
stability runs and `scripts/affected_tests.py` in one worktree)
create, flush and drop each other's tables: 9 correct tests failed and the
push was refused (K320.4). So every pytest run takes this lock, one per
database name, for its whole session (the root `conftest.py`), and a second
run on the same name waits for the first. Runs on other names (other
worktrees) never wait. The e2e runs keep the machine-wide lock of
`scripts/e2e.py` (K286) on top of this one.

The lock is a file in $TMPDIR (`SYMBAN_TEST_DB_LOCK_DIR` overrides the
folder). The kernel drops a flock when its process dies, so a killed run
never leaves it stuck.
"""

from __future__ import annotations

import fcntl
import os
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import IO


def lock_path(database: str) -> Path:
    folder = Path(os.environ.get("SYMBAN_TEST_DB_LOCK_DIR", tempfile.gettempdir()))
    # A database name may hold characters a file name should not.
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", database)
    return folder / f"symban-test-db-{safe}.lock"


def acquire(database: str, announce: Callable[[str], None]) -> IO[str]:
    """Hold the lock of `database`, waiting (after `announce`-ing why) while
    another run holds it. Keep the returned file open to keep the lock."""
    # "a+": opening must not wipe the holder's line before we hold the lock.
    file = lock_path(database).open("a+")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.seek(0)
        holder = file.read().strip() or "?"
        announce(
            f"Waiting for test database {database!r} ({lock_path(database)}): "
            f"another pytest run uses it ({holder}).\n"
            "Two runs on one test database drop each other's tables and fail "
            "correct tests (K348). This run starts when that one ends; to run "
            "both at once, give this worktree its own DATABASE_URL name."
        )
        fcntl.flock(file, fcntl.LOCK_EX)
    file.seek(0)
    file.truncate()
    file.write(f"pid {os.getpid()}: {' '.join(sys.argv)}")
    file.flush()
    return file


def release(file: IO[str]) -> None:
    fcntl.flock(file, fcntl.LOCK_UN)
    file.close()
