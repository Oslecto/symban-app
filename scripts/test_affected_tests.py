"""Tests for the changed-files tests runner (K318, narrowed in K366).

Selection runs on this repo's real files; git runs for real on temporary
repos. Only the pytest run is replaced, at its function boundary.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from scripts import affected_tests
from scripts import subagent_stop_check as hook

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parent.parent


def test_a_changed_module_runs_its_colocated_test_only() -> None:
    # K366 (the owner): no importers any more; the full suite is Review's.
    tests, untested = affected_tests.tests_for(["apps/tasks/domain/attachments.py"], REPO)

    assert tests == ["apps/tasks/domain/test_attachments.py"]
    assert untested == []


def test_a_changed_form_runs_the_reach_gate_on_every_form_field() -> None:
    # K445: the reach gate walks every form without naming the file, so a new
    # field left unclassified in core/reach.py only failed in Review's full suite.
    tests, untested = affected_tests.tests_for(["apps/agents/forms.py"], REPO)

    assert tests == [
        "apps/agents/test_forms.py",
        "core/test_reach.py::test_every_field_of_a_form_is_classified",
    ]
    assert untested == []


def test_a_changed_test_file_runs_itself() -> None:
    tests, _ = affected_tests.tests_for(["core/test_user_action.py", "scripts/test_e2e.py"], REPO)

    assert tests == ["core/test_user_action.py", "scripts/test_e2e.py"]


def test_a_changed_script_or_its_js_test_runs_the_tests_that_name_it() -> None:
    files = [
        "apps/boards/static/boards/agents_chip.js",
        "apps/boards/static/boards/agents_chip.test.js",
    ]

    tests, untested = affected_tests.tests_for(files, REPO)

    # The e2e test is selected too; pytest's `-m "not e2e"` leaves it to Review.
    assert tests == [
        "apps/boards/test_agents_chip.py",
        "apps/boards/test_e2e_board.py",
        "apps/boards/test_views.py",
    ]
    assert untested == []


def test_files_without_a_test_are_reported_not_run() -> None:
    # field_filter.test.js has no Python test running it.
    files = [
        "apps/tasks/domain/__init__.py",
        "apps/boards/static/boards/field_filter.test.js",
        "docs/mcp.md",
        "CLAUDE.md",
    ]

    tests, untested = affected_tests.tests_for(files, REPO)

    assert tests == []
    assert untested == [
        "apps/tasks/domain/__init__.py",
        "apps/boards/static/boards/field_filter.test.js",
    ]


def test_a_deleted_file_selects_nothing() -> None:
    files = ["apps/tasks/domain/gone_for_good.py", "apps/tasks/domain/test_gone_for_good.py"]

    assert affected_tests.tests_for(files, REPO) == ([], [])


def test_measured_files_are_the_changed_domain_and_usecase_modules() -> None:
    files = [
        "apps/boards/usecases/_access.py",
        "apps/boards/usecases/test_get_board_access.py",
        "apps/boards/usecases/__init__.py",
        "apps/boards/domain/__init__.py",
        "apps/boards/domain/access.py",
        "apps/boards/gateways/board_access_gateway.py",
        "apps/boards/views.py",
        "apps/tasks/domain/gone_for_good.py",
        "core/reach.py",
        "docs/webhooks.md",
    ]

    assert affected_tests.measured_files(files, REPO) == [
        "apps/boards/domain/access.py",
        "apps/boards/usecases/_access.py",
    ]


def test_only_changed_lines_and_branches_without_coverage_count() -> None:
    # K404 review: exceptions.py has old lines only other apps' tests reach.
    report = {
        "apps/x/domain/exceptions.py": {"missing_lines": [25, 32], "missing_branches": []},
        "apps/x/usecases/_access.py": {
            "missing_lines": [83, 90],
            "missing_branches": [[80, 83], [86, -84], [95, 97]],
        },
    }
    changed = {
        "apps/x/domain/exceptions.py": {40, 41},
        "apps/x/usecases/_access.py": {80, 83, 86},
    }

    assert affected_tests.uncovered_changes(report, changed) == {
        "apps/x/usecases/_access.py": ["83", "80->83", "86->exit"],
    }


def test_pytest_command_without_measured_files_is_a_plain_run() -> None:
    assert affected_tests.pytest_command(["core/test_reach.py"], []) == [
        "uv",
        "run",
        "pytest",
        "core/test_reach.py",
    ]


def test_pytest_command_collects_the_measured_folders_only() -> None:
    measured = ["apps/boards/domain/access.py", "apps/boards/usecases/_access.py"]

    assert affected_tests.pytest_command(["apps/boards/domain/test_access.py"], measured) == [
        "uv",
        "run",
        "pytest",
        "--cov=apps/boards/domain",
        "--cov=apps/boards/usecases",
        "--cov-report=",
        "--cov-fail-under=0",
        "apps/boards/domain/test_access.py",
    ]


def test_the_marker_name_matches_the_stop_hook() -> None:
    assert affected_tests.GREEN_MARKER == hook.GREEN_MARKER


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


DO_IT = """def do(x):
    if x:
        return 1
    return 2
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repo with origin/main, and a branch on top that changes apps/tasks."""
    path = tmp_path / "repo"
    (path / "apps" / "tasks").mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "dev@example.com")
    _git(path, "config", "user.name", "Dev")
    (path / "README.md").write_text("hello\n")
    _git(path, "add", "README.md")
    _git(path, "commit", "-q", "-m", "init")
    _git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(path, "checkout", "-q", "-b", "feat/k1")
    (path / "apps" / "tasks" / "only_here.py").write_text("x = 1\n")
    (path / "apps" / "tasks" / "test_only_here.py").write_text("def test_x(): pass\n")
    usecases = path / "apps" / "tasks" / "usecases"
    usecases.mkdir()
    (usecases / "__init__.py").write_text("")
    (usecases / "do_it.py").write_text(DO_IT)
    (usecases / "test_do_it.py").write_text("def test_y(): pass\n")
    _git(path, "add", "apps")
    _git(path, "commit", "-q", "-m", "change tasks")
    return path


def _marker(repo: Path) -> Path:
    return Path(_git(repo, "rev-parse", "--absolute-git-dir")) / affected_tests.GREEN_MARKER


def test_changed_files_has_branch_commits_local_edits_and_new_files(repo: Path) -> None:
    (repo / "README.md").write_text("edited\n")
    (repo / "apps" / "tasks" / "new.py").write_text("y = 2\n")

    files = affected_tests.changed_files(repo, "origin/main")

    assert sorted(files) == [
        "README.md",
        "apps/tasks/new.py",
        "apps/tasks/only_here.py",
        "apps/tasks/test_only_here.py",
        "apps/tasks/usecases/__init__.py",
        "apps/tasks/usecases/do_it.py",
        "apps/tasks/usecases/test_do_it.py",
    ]


def _measure(repo: Path, calls: str = "") -> affected_tests.RunTests:
    """A pytest stand-in that really measures: runs do_it.py and `calls` under coverage.

    With no `calls` it runs nothing, like a test run that never imports the module.
    """

    def run(targets: list[str], measured: list[str], data_file: Path) -> int:
        if not calls:
            return 0
        module = repo / "apps" / "tasks" / "usecases" / "do_it.py"
        driver = data_file.with_name("drive.py")
        driver.write_text(f"import runpy\ndo = runpy.run_path({str(module)!r})['do']\n{calls}\n")
        coverage_run = [sys.executable, "-m", "coverage", "run", "--branch"]
        options = [f"--data-file={data_file}", f"--source={repo / 'apps'}", str(driver)]
        # The driver's folder has no coverage config: only these options apply.
        subprocess.run([*coverage_run, *options], cwd=driver.parent, check=True)
        return 0

    return run


def _commit_on_top(repo: Path, path: str, text: str) -> None:
    """A new commit changing one file; `--base HEAD~1` then sees only this change."""
    (repo / path).write_text(text)
    _git(repo, "commit", "-q", "-am", f"change {path}")


def test_changed_lines_are_the_added_or_changed_lines_and_whole_new_files(repo: Path) -> None:
    (repo / "apps" / "tasks" / "usecases" / "do_it.py").write_text(
        DO_IT.replace("return 1", "return 10") + "\n\ndef more():\n    return 3\n"
    )
    (repo / "apps" / "tasks" / "usecases" / "fresh.py").write_text("a = 1\nb = 2\n")

    lines = affected_tests.changed_lines(
        repo, "HEAD", ["apps/tasks/usecases/do_it.py", "apps/tasks/usecases/fresh.py"]
    )

    assert lines == {
        "apps/tasks/usecases/do_it.py": {3, 5, 6, 7, 8},
        "apps/tasks/usecases/fresh.py": {1, 2},
    }


def test_green_run_records_the_head(repo: Path) -> None:
    ran: list[tuple[list[str], list[str]]] = []
    measure = _measure(repo, "do(1)\ndo(0)")

    def run_tests(targets: list[str], measured: list[str], data_file: Path) -> int:
        ran.append((targets, measured))
        return measure(targets, measured, data_file)

    code = affected_tests.main([], repo, run_tests)

    assert code == 0
    assert ran == [
        (
            ["apps/tasks/test_only_here.py", "apps/tasks/usecases/test_do_it.py"],
            ["apps/tasks/usecases/do_it.py"],
        )
    ]
    assert _marker(repo).read_text().strip() == _git(repo, "rev-parse", "HEAD")


def test_a_changed_line_and_branch_no_test_covers_is_red(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _marker(repo).write_text(_git(repo, "rev-parse", "HEAD") + "\n")

    code = affected_tests.main([], repo, _measure(repo, "do(1)"))

    assert code == 1
    assert not _marker(repo).exists()
    assert (
        "apps/tasks/usecases/do_it.py: changed and not covered: 4, 2->4" in capsys.readouterr().out
    )


def test_an_old_uncovered_line_the_branch_did_not_change_is_green(repo: Path) -> None:
    # Line 4 is still uncovered, but only line 3 changed.
    _commit_on_top(repo, "apps/tasks/usecases/do_it.py", DO_IT.replace("return 1", "return 10"))

    code = affected_tests.main(["--base", "HEAD~1"], repo, _measure(repo, "do(1)"))

    assert code == 0


def test_a_module_no_test_reaches_is_red_on_a_changed_statement(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "apps" / "tasks" / "usecases" / "test_do_it.py").unlink()
    _git(repo, "commit", "-q", "-am", "drop the test")

    code = affected_tests.main([], repo, _measure(repo))

    assert code == 1
    assert "do_it.py: changed and not covered: 1, 2, 3, 4" in capsys.readouterr().out


def test_a_module_no_test_reaches_is_green_on_a_changed_comment(repo: Path) -> None:
    (repo / "apps" / "tasks" / "usecases" / "test_do_it.py").unlink()
    _git(repo, "commit", "-q", "-am", "drop the test")
    _commit_on_top(repo, "apps/tasks/usecases/do_it.py", "# Why it does it.\n" + DO_IT)

    code = affected_tests.main(["--base", "HEAD~1"], repo, _measure(repo))

    assert code == 0


def test_a_changed_helper_without_its_own_test_runs_its_importers_tests(repo: Path) -> None:
    usecases = repo / "apps" / "tasks" / "usecases"
    (usecases / "_shared.py").write_text("z = 1\n")
    (usecases / "do_it.py").write_text("from apps.tasks.usecases._shared import z\n" + DO_IT)
    (usecases / "unrelated.py").write_text("w = 1  # not_shared\n")
    (usecases / "test_unrelated.py").write_text("def test_w(): pass\n")

    tests, untested = affected_tests.tests_for(["apps/tasks/usecases/_shared.py"], repo)

    assert tests == ["apps/tasks/usecases/test_do_it.py"]
    assert untested == []


def test_red_run_records_nothing_and_drops_an_old_marker(repo: Path) -> None:
    _marker(repo).write_text(_git(repo, "rev-parse", "HEAD") + "\n")

    code = affected_tests.main([], repo, lambda targets, measured, data_file: 1)

    assert code == 1
    assert not _marker(repo).exists()


def test_green_run_with_local_changes_records_nothing(repo: Path) -> None:
    (repo / "apps" / "tasks" / "only_here.py").write_text("x = 2\n")

    code = affected_tests.main([], repo, _measure(repo, "do(1)\ndo(0)"))

    assert code == 1
    assert not _marker(repo).exists()


def test_nothing_to_test_is_green(repo: Path) -> None:
    def run_tests(targets: list[str], measured: list[str], data_file: Path) -> int:
        raise AssertionError("no tests to run")

    code = affected_tests.main(["--base", "HEAD"], repo, run_tests)

    assert code == 0
    assert _marker(repo).read_text().strip() == _git(repo, "rev-parse", "HEAD")


def test_no_domain_or_usecase_change_measures_nothing(repo: Path) -> None:
    _git(repo, "rm", "-q", "-r", "apps/tasks/usecases")
    _git(repo, "commit", "-q", "-m", "drop usecases")
    ran: list[tuple[list[str], list[str]]] = []

    def run_tests(targets: list[str], measured: list[str], data_file: Path) -> int:
        ran.append((targets, measured))
        return 0

    assert affected_tests.main([], repo, run_tests) == 0
    assert ran == [(["apps/tasks/test_only_here.py"], [])]


def test_tests_naming_finds_the_test_files_that_mention_a_module(repo: Path) -> None:
    (repo / "apps" / "tasks" / "test_views.py").write_text(
        "from apps.tasks.usecases import do_it\n"
    )
    (repo / "apps" / "tasks" / "test_other.py").write_text("undo_it = 1\n")

    assert affected_tests.tests_naming(["apps/tasks/usecases/do_it.py"], repo) == [
        "apps/tasks/test_views.py"
    ]


def test_a_gap_gets_one_wider_run_with_the_tests_that_name_the_module(repo: Path) -> None:
    # do_it.py has no test of its own; a view test on main that names it covers it.
    (repo / "apps" / "tasks" / "usecases" / "test_do_it.py").unlink()
    (repo / "apps" / "tasks" / "test_views.py").write_text(
        "from apps.tasks.usecases import do_it\n"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "a view test names do_it")
    _commit_on_top(repo, "apps/tasks/usecases/do_it.py", DO_IT.replace("return 1", "return 10"))
    ran: list[list[str]] = []
    measure = _measure(repo, "do(1)\ndo(0)")

    def run_tests(targets: list[str], measured: list[str], data_file: Path) -> int:
        ran.append(targets)
        return measure(targets, measured, data_file)

    code = affected_tests.main(["--base", "HEAD~1"], repo, run_tests)

    assert code == 0
    assert ran == [["apps/tasks/test_views.py"]]
