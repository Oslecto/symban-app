"""Tests for the e2e runner (K286): the machine lock, the wait for load, the
choice of tests from the changed files and the stop at the first red run.

No browser here: the runs are small Python commands, the lock is a real file
locked by real processes.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

from scripts import e2e

pytestmark = pytest.mark.unit

# Before the autouse fixture below replaces it.
REAL_BUILD_CSS = list(getattr(e2e, "BUILD_CSS", []))


@pytest.fixture(autouse=True)
def no_css_build(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real build downloads the Tailwind CLI (scripts/test_tailwind.py
    covers it); here it is a command that succeeds."""
    monkeypatch.setattr(e2e, "BUILD_CSS", [sys.executable, "-c", "pass"])


@pytest.fixture
def lock_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "e2e.lock"
    monkeypatch.setenv("SYMBAN_E2E_LOCK", str(path))
    return path


def _hold_the_lock(release: Path) -> subprocess.Popen[str]:
    """Another process that takes the e2e lock and keeps it until `release`
    exists: a second e2e run on the same machine."""
    code = (
        "import pathlib, sys, time\n"
        "from scripts import e2e\n"
        "with e2e.e2e_lock():\n"
        "    print('locked', flush=True)\n"
        f"    while not pathlib.Path({str(release)!r}).exists():\n"
        "        time.sleep(0.05)\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code],
        cwd=Path(e2e.__file__).parent.parent,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert child.stdout is not None
    assert child.stdout.readline().strip() == "locked"
    return child


class TestLock:
    def test_a_second_run_waits_until_the_first_releases_the_lock(
        self, lock_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        release = tmp_path / "release"
        child = _hold_the_lock(release)
        try:
            assert e2e.try_lock() is False

            def release_soon() -> None:
                time.sleep(0.3)
                release.touch()

            threading.Thread(target=release_soon).start()
            started = time.monotonic()
            with e2e.e2e_lock():
                waited = time.monotonic() - started
        finally:
            release.touch()
            child.wait(timeout=10)

        assert waited >= 0.25
        assert f"pid {child.pid}" in capsys.readouterr().out

    def test_a_free_lock_is_taken_at_once(self, lock_path: Path) -> None:
        with e2e.e2e_lock():
            assert e2e.try_lock() is False
        assert e2e.try_lock() is True


class TestWaitForLoad:
    def test_waits_until_the_load_drops_below_the_cores(self) -> None:
        loads = iter([20.0, 12.0, 10.5])
        sleeps: list[float] = []

        calm = e2e.wait_for_load(
            cores=11, poll_s=5, max_wait_s=60, load=lambda: next(loads), sleep=sleeps.append
        )

        assert calm is True
        assert sleeps == [5, 5]

    def test_gives_up_after_the_maximum_wait(self) -> None:
        sleeps: list[float] = []

        calm = e2e.wait_for_load(
            cores=11, poll_s=5, max_wait_s=12, load=lambda: 40.0, sleep=sleeps.append
        )

        assert calm is False
        assert sleeps == [5, 5]


class TestTargets:
    def test_changed_e2e_files_are_the_targets(self, tmp_path: Path) -> None:
        test = tmp_path / "apps" / "boards" / "test_e2e_board.py"
        test.parent.mkdir(parents=True)
        test.touch()

        assert e2e.targets([str(test)]) == [str(test)]

    @pytest.mark.parametrize("conftest", ["apps/conftest.py", "core/conftest.py"])
    def test_a_changed_conftest_runs_every_e2e_test(self, conftest: str) -> None:
        # No path: pytest falls back to `testpaths`, so the e2e tests of
        # apps/ and core/ (core/conftest.py reuses apps/conftest.py) all run.
        assert e2e.targets(["apps/boards/test_e2e_board.py", conftest]) == e2e.ALL_E2E

    def test_a_changed_core_e2e_file_is_a_target(self, tmp_path: Path) -> None:
        test = tmp_path / "core" / "test_e2e_home.py"
        test.parent.mkdir()
        test.touch()

        assert e2e.targets([str(test)]) == [str(test)]

    def test_a_deleted_test_is_not_a_target(self, tmp_path: Path) -> None:
        assert e2e.targets([str(tmp_path / "test_e2e_gone.py")]) is None


def _tracked(pattern: str) -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", pattern], cwd=e2e.ROOT, capture_output=True, text=True, check=True
    )
    return listed.stdout.split()


class TestE2EFiles:
    """The barrier on the file pattern (K286 review): an e2e test or a
    conftest that `E2E_FILES` does not match changes without its stability
    runs, in silence. A new e2e folder must widen `E2E_FILES`."""

    @pytest.mark.parametrize("glob", ["*test_e2e_*.py", "*conftest.py"])
    def test_the_pattern_sees_every_tracked_e2e_test_and_conftest(self, glob: str) -> None:
        tracked = _tracked(glob)

        assert tracked, f"git ls-files {glob} found nothing: the check would pass empty"
        assert [name for name in tracked if not e2e.E2E_FILES.search(name)] == []

    @pytest.mark.parametrize(
        "name",
        ["core/test_e2e_home.py", "core/conftest.py", "conftest.py", "apps/a/b/test_e2e_x.py"],
    )
    def test_the_pattern_sees_new_e2e_files(self, name: str) -> None:
        assert e2e.E2E_FILES.search(name)

    @pytest.mark.parametrize(
        "name", ["apps/boards/test_views.py", "scripts/test_e2e.py", "scripts/conftest.py"]
    )
    def test_the_pattern_skips_other_files(self, name: str) -> None:
        assert not e2e.E2E_FILES.search(name)


class TestNoCommitHook:
    def test_a_commit_does_not_run_the_stability_proof(self) -> None:
        # K366 (the owner): the runs moved from the Dev's commit to Review, once,
        # on the commit that goes into main.
        config = yaml.safe_load((e2e.ROOT / ".pre-commit-config.yaml").read_text())
        entries = [hook.get("entry", "") for repo in config["repos"] for hook in repo["hooks"]]

        assert [entry for entry in entries if "e2e.py" in entry] == []


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


class TestChangedFiles:
    def test_lists_the_e2e_files_changed_since_the_base(self, tmp_path: Path) -> None:
        _git(tmp_path, "init", "-q", "-b", "trunk")
        _git(
            tmp_path,
            "-c",
            "user.email=a@b",
            "-c",
            "user.name=a",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "base",
        )
        _git(tmp_path, "checkout", "-q", "-b", "feature")
        for name in [
            "apps/boards/test_e2e_board.py",
            "apps/conftest.py",
            "apps/boards/views.py",
            "scripts/conftest.py",
        ]:
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).touch()
        _git(tmp_path, "add", ".")
        _git(tmp_path, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "x")

        assert e2e.changed_files("trunk", tmp_path) == [
            "apps/boards/test_e2e_board.py",
            "apps/conftest.py",
        ]


class TestRunUntilRed:
    def _flaky(self, tmp_path: Path, fail_on: int) -> list[str]:
        """A command that counts its runs in a file and fails on run `fail_on`."""
        counter = tmp_path / "count"
        code = (
            "import pathlib, sys\n"
            f"p = pathlib.Path({str(counter)!r})\n"
            "n = int(p.read_text()) + 1 if p.exists() else 1\n"
            "p.write_text(str(n))\n"
            f"sys.exit(1 if n == {fail_on} else 0)\n"
        )
        return [sys.executable, "-c", code]

    def test_stops_at_the_first_red_run(self, tmp_path: Path) -> None:
        red = e2e.run_until_red(self._flaky(tmp_path, fail_on=3), runs=20)

        assert red == 3
        assert (tmp_path / "count").read_text() == "3"

    def test_all_green_runs_every_time(self, tmp_path: Path) -> None:
        red = e2e.run_until_red(self._flaky(tmp_path, fail_on=0), runs=5)

        assert red is None
        assert (tmp_path / "count").read_text() == "5"


class TestStability:
    def test_nothing_to_run_passes_without_waiting(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def no_run(command: list[str], runs: int) -> int | None:
            raise AssertionError("no e2e file changed: nothing should run")

        monkeypatch.setattr(e2e, "run_until_red", no_run)

        assert e2e.main(["stability", "apps/boards/views.py"]) == 0
        assert "no e2e test or conftest.py changed" in capsys.readouterr().out

    def test_a_red_run_fails_and_says_to_wait_on_page_state(
        self,
        lock_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        calls: list[tuple[list[str], int]] = []

        def red_on_four(command: list[str], runs: int) -> int | None:
            calls.append((command, runs))
            return 4

        monkeypatch.setattr(e2e, "run_until_red", red_on_four)
        monkeypatch.setattr(e2e, "wait_for_load", lambda **_: True)

        assert e2e.main(["stability", "apps/conftest.py"]) == 1

        [(command, runs)] = calls
        assert runs == 5
        assert command == e2e.PYTEST
        assert command[command.index("--output") + 1] == str(e2e.OUTPUT)
        out = capsys.readouterr().out
        assert "run 4 of 5" in out
        assert "expect(" in out
        assert "networkidle" in out
        assert "timeout" in out

    def test_runs_takes_another_number(
        self, lock_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        calls: list[int] = []
        monkeypatch.setattr(e2e, "run_until_red", lambda command, runs: calls.append(runs))
        monkeypatch.setattr(e2e, "wait_for_load", lambda **_: True)

        assert e2e.main(["stability", "--runs", "2", "apps/conftest.py"]) == 0

        assert calls == [2]
        assert "2 of 2 runs green" in capsys.readouterr().out

    def test_without_files_runs_what_changed_since_the_base(
        self, lock_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bases: list[tuple[str, Path]] = []
        commands: list[list[str]] = []

        def changed(base: str, root: Path) -> list[str]:
            bases.append((base, root))
            return ["apps/conftest.py"]

        monkeypatch.setattr(e2e, "changed_files", changed)
        monkeypatch.setattr(e2e, "run_until_red", lambda command, runs: commands.append(command))
        monkeypatch.setattr(e2e, "wait_for_load", lambda **_: True)

        assert e2e.main(["stability"]) == 0
        assert e2e.main(["stability", "--base", "origin/feat"]) == 0

        assert bases == [("origin/main", e2e.ROOT), ("origin/feat", e2e.ROOT)]
        assert commands == [e2e.PYTEST, e2e.PYTEST]


class TestRun:
    def test_a_red_run_prints_where_the_trace_is(
        self,
        lock_path: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        trace = tmp_path / "apps-boards-test-e2e-board-py-test-drags-360px" / "trace.zip"
        trace.parent.mkdir()
        trace.touch()
        monkeypatch.setattr(e2e, "OUTPUT", tmp_path)
        monkeypatch.setattr(e2e, "PYTEST", [sys.executable, "-c", "import sys; sys.exit(1)"])

        assert e2e.run(["-k", "drags"]) == 1

        out = capsys.readouterr().out
        assert str(trace) in out
        assert "playwright show-trace" in out

    def test_a_green_run_holds_the_lock_and_passes_the_arguments(
        self, lock_path: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        seen = tmp_path / "seen"
        code = (
            "import pathlib, sys\n"
            "from scripts import e2e\n"
            f"pathlib.Path({str(seen)!r}).write_text(f'{{e2e.try_lock()}} {{sys.argv[1:]}}')\n"
        )
        monkeypatch.setattr(e2e, "PYTEST", [sys.executable, "-c", code])

        assert e2e.run(["-k", "drags"]) == 0
        assert seen.read_text() == "False ['-k', 'drags']"


class TestBuildsTheCssFirst:
    """K90.2: the pages under test link the built Tailwind CSS, which is not in
    git: without it every e2e test would see an unstyled page."""

    def test_the_build_is_the_tailwind_script(self) -> None:
        assert [
            sys.executable,
            str(e2e.ROOT / "scripts" / "tailwind.py"),
            "build",
        ] == REAL_BUILD_CSS

    def test_run_builds_before_pytest(
        self, lock_path: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        log = tmp_path / "log"
        step = "import pathlib, sys; pathlib.Path({!r}).open('a').write(sys.argv[1] + ' ')"
        monkeypatch.setattr(e2e, "BUILD_CSS", [sys.executable, "-c", step.format(str(log)), "css"])
        monkeypatch.setattr(e2e, "PYTEST", [sys.executable, "-c", step.format(str(log)), "pytest"])

        assert e2e.run([]) == 0
        assert log.read_text() == "css pytest "

    def test_a_failed_build_runs_no_test(
        self, lock_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(e2e, "BUILD_CSS", [sys.executable, "-c", "import sys; sys.exit(3)"])
        monkeypatch.setattr(e2e, "PYTEST", [sys.executable, "-c", "raise SystemExit('ran')"])
        monkeypatch.setattr(e2e, "run_until_red", lambda command, runs: pytest.fail("ran"))
        monkeypatch.setattr(e2e, "wait_for_load", lambda **_: True)

        assert e2e.run([]) == 3
        assert e2e.main(["stability", "apps/conftest.py"]) == 3
