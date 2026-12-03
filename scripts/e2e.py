"""Run the browser (e2e) tests one at a time per machine (K286).

    uv run python scripts/e2e.py run [pytest args...]
        The e2e suite (`pytest -m e2e`), the way Review runs it before a merge.
    uv run python scripts/e2e.py stability [--runs 5] [--base origin/main] [files...]
        Review, once, on the commit that goes into main, next to `run`: the
        changed `test_e2e_*.py` (every e2e test when a `conftest.py` changed)
        5 times in a row, stopping at the first red. Without files, the e2e
        files changed since the merge base with `--base`.

Why (K278.1): an e2e test that passed every run on the Dev's machine failed
3 in 22 in review. A flaky gate gets "fixed" by running it again, so a
changed e2e test has to pass several runs in a row. K366 (the owner): 5 runs, by
Review only; the 20 runs on every Dev commit queued 4 Devs on the lock. An e2e
test that turns out flaky later gets its own card.

Both commands take one lock per machine (a file in $TMPDIR, `SYMBAN_E2E_LOCK`
overrides it), so two e2e runs never compete for the CPU: a starved live
server made correct pages fail. Full suites do not take the lock and keep
running in parallel; like every pytest run, an e2e run also holds the lock of
its test database (`scripts/db_lock.py`, K348), so a suite on the same
database waits for it. Before its runs, `stability` also waits (up to
15 min) for the load average to drop below the core count.

Both first build the Tailwind CSS (scripts/tailwind.py, K90.2): the pages
link it and it is not in git.

A failed run keeps a Playwright trace and a screenshot of each failed test
(`--tracing retain-on-failure --screenshot only-on-failure` in addopts) in
`test-results/`; the path is printed.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "test-results"
PYTEST = [sys.executable, "-m", "pytest", "-m", "e2e", "--output", str(OUTPUT)]
BUILD_CSS = [sys.executable, str(ROOT / "scripts" / "tailwind.py"), "build"]
# No path: pytest collects its `testpaths` (pyproject.toml), every e2e test.
ALL_E2E: list[str] = []
STABILITY_RUNS = 5
# The e2e tests and the conftest.py files that feed them: any depth of apps/
# and core/, plus the root conftest.py (K348: every run, e2e too, loads it).
# scripts/test_e2e.py fails when a tracked e2e test or conftest.py falls
# outside it.
E2E_FILES = re.compile(r"^(conftest\.py|(apps|core)/(.*/)?(conftest\.py|test_e2e_[^/]*\.py))$")
LOAD_POLL_S = 15.0
LOAD_MAX_WAIT_S = 15 * 60.0

FLAKY_HINT = """\
A test that fails only sometimes waits on time, not on the page. Do not raise
a timeout (nor E2E_TIMEOUT_MS): wait for the state a person would see before
acting on it, e.g. expect(locator).to_be_visible(), expect(page).to_have_url(...),
expect(locator).to_have_text(...), or page.wait_for_load_state("networkidle")
before a reload that must see a saved change."""


def _lock_path() -> Path:
    default = Path(tempfile.gettempdir()) / "symban-e2e.lock"
    return Path(os.environ.get("SYMBAN_E2E_LOCK", default))


def _open_lock() -> IO[str]:
    # "a+": opening must not wipe the holder's pid before we hold the lock.
    return _lock_path().open("a+")


def try_lock() -> bool:
    """Whether the e2e lock is free right now (taken and released at once)."""
    with _open_lock() as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(file, fcntl.LOCK_UN)
        return True


@contextmanager
def e2e_lock() -> Iterator[None]:
    """Hold the machine's e2e lock, waiting for the run that holds it. The
    kernel drops a flock when its process dies, so a killed run never
    leaves the lock stuck."""
    with _open_lock() as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            file.seek(0)
            holder = file.read().strip() or "?"
            print(f"Waiting for the e2e lock ({_lock_path()}): pid {holder} holds it.", flush=True)
            fcntl.flock(file, fcntl.LOCK_EX)
        file.seek(0)
        file.truncate()
        file.write(str(os.getpid()))
        file.flush()
        try:
            yield
        finally:
            fcntl.flock(file, fcntl.LOCK_UN)


def _one_minute_load() -> float:
    # Not `sysctl vm.loadavg` or `uptime`: their text uses the locale's
    # decimal comma (pt-BR prints "2,13").
    return os.getloadavg()[0]


def wait_for_load(
    *,
    cores: int,
    poll_s: float,
    max_wait_s: float,
    load: Callable[[], float],
    sleep: Callable[[float], None],
) -> bool:
    """Wait until the 1-minute load is below `cores`. False when it is still
    above it after `max_wait_s`."""
    waited = 0.0
    while (current := load()) >= cores:
        if waited + poll_s > max_wait_s:
            return False
        print(f"Load {current:.1f} on {cores} cores: waiting {poll_s:.0f} s.", flush=True)
        sleep(poll_s)
        waited += poll_s
    return True


def targets(files: list[str]) -> list[str] | None:
    """The pytest paths to run for the changed files, None when there is
    nothing to run. A changed conftest.py runs every e2e test (`ALL_E2E`):
    core/conftest.py reuses apps/conftest.py, so a fixture change reaches
    more than its own folder. Else, the changed e2e test files still on disk."""
    if any(Path(name).name == "conftest.py" for name in files):
        return ALL_E2E
    changed = [
        name for name in files if Path(name).name.startswith("test_e2e_") and Path(name).exists()
    ]
    return changed or None


def changed_files(base: str, root: Path) -> list[str]:
    """The e2e files (`E2E_FILES`) changed from the merge base with `base` to HEAD."""
    diff = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return [name for name in diff.stdout.split() if E2E_FILES.search(name)]


def run_until_red(command: list[str], runs: int) -> int | None:
    """Run `command` up to `runs` times; the number of the first red run,
    or None when all were green."""
    for run in range(1, runs + 1):
        print(f"\n=== e2e stability: run {run} of {runs} ===", flush=True)
        if subprocess.run(command, cwd=ROOT, check=False).returncode != 0:
            return run
    return None


def _report_artifacts() -> None:
    found = sorted(OUTPUT.rglob("trace.zip")) + sorted(OUTPUT.rglob("*.png"))
    print(f"\nArtifacts of the failed tests: {OUTPUT}")
    for path in found:
        print(f"  {path}")
    if found:
        print("Open a trace with: uv run playwright show-trace <trace.zip>")


def build_css() -> int:
    """K90.2: the pages link the built Tailwind CSS, which is not in git."""
    return subprocess.run(BUILD_CSS, cwd=ROOT, check=False).returncode


def run(args: list[str]) -> int:
    if built := build_css():
        return built
    with e2e_lock():
        code = subprocess.run([*PYTEST, *args], cwd=ROOT, check=False).returncode
    if code != 0:
        _report_artifacts()
    return code


def stability(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="e2e.py stability")
    parser.add_argument("--runs", type=int, default=STABILITY_RUNS)
    parser.add_argument("--base", default="origin/main", help="branch to diff against")
    parser.add_argument("files", nargs="*", help="default: the e2e files changed since --base")
    args = parser.parse_args(argv)
    runs: int = args.runs
    chosen = targets(args.files or changed_files(args.base, ROOT))
    if chosen is None:
        print("e2e stability: no e2e test or conftest.py changed, nothing to run.")
        return 0
    if built := build_css():
        return built
    label = " ".join(chosen) or "every e2e test"
    cores = os.cpu_count() or 1
    calm = wait_for_load(
        cores=cores,
        poll_s=LOAD_POLL_S,
        max_wait_s=LOAD_MAX_WAIT_S,
        load=_one_minute_load,
        sleep=time.sleep,
    )
    if not calm:
        print(f"Load still above {cores} after {LOAD_MAX_WAIT_S / 60:.0f} min: running anyway.")
    with e2e_lock():
        red = run_until_red([*PYTEST, *chosen], runs)
    if red is None:
        print(f"\ne2e stability: {runs} of {runs} runs green ({label}).")
        return 0
    print(f"\ne2e stability: red on run {red} of {runs} ({label}).")
    print(FLAKY_HINT)
    _report_artifacts()
    return 1


def main(argv: list[str]) -> int:
    if argv[:1] == ["run"]:
        return run(argv[1:])
    if argv[:1] == ["stability"]:
        return stability(argv[1:])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
