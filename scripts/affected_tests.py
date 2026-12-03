"""Run the tests of the files the branch changed (K318, narrowed in K366).

    uv run python scripts/affected_tests.py [--base origin/main]

It takes the files changed since the merge base with `--base` (commits, local
edits and new files) and runs `uv run pytest` on their tests only:

- a changed test file (`test_*.py`) runs itself;
- a changed module `x.py` runs its co-located `test_x.py`;
- a changed `apps/<app>/forms.py` also runs the reach gate on every form
  field (K445), which names no form file;
- any other changed file under `apps`, `core`, `config` or `scripts` (a
  script, a `*.test.js`, a template) runs the `test_*.py` of its app (or of
  that root) that name it; `x.js` also counts as named by `x.test.js`.

A changed `.py` or `.js` with no test is listed, not run.

K404: the lines and branches the branch adds or changes in a module of
`apps/*/domain/` or `apps/*/usecases/` must be covered by the tests it runs
(that layer's 100% gate would send the PR back from Review anyway). Only those
lines count: an old line that only other apps' tests reach is Review's full
suite's business, not this run's. A module there without a `test_x.py` (a
`_helper.py`) runs the co-located tests of the sibling modules that import it.
A changed line those tests leave uncovered gets one wider run, with every test
file that names the module; still uncovered there, the run is red.
Why so narrow (K366,
the owner: run only its own files and leave the full run to Review, even if the
PR comes back): the importers of a `core/` module are almost the whole suite, and
the full suite is Review's, once per PR. K318 ran the importers too; Review
may now send back what only they would have caught.

When the run is green and the worktree is clean, it writes the HEAD SHA to
`GREEN_MARKER` in the worktree's git dir (never committed). The Dev's stop hook
(`scripts/subagent_stop_check.py --require-affected-tests`) refuses to stop
without that marker at HEAD.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

import coverage

GREEN_MARKER = "symban-affected-tests-green"
ROOTS = ("apps", "core", "config", "scripts")
# Changed files listed when no test covers them.
CODE = (".py", ".js")
# Layers held at 100% coverage (CLAUDE.md, "Tests").
MEASURED = ("domain", "usecases")
# K445: core/reach.py classifies every form field and its gate walks all forms
# without naming them, so no name match picks it for a changed form.
REACH_GATE = "core/test_reach.py::test_every_field_of_a_form_is_classified"
HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
# Runs the targets; with measured files, collects their coverage into the data file.
# Coverage's JSON entry of a file; Any because its lists mix shapes:
# "missing_lines" holds ints, "missing_branches" [from, to] pairs.
FileReport = dict[str, list[Any]]
RunTests = Callable[[list[str], list[str], Path], int]


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def changed_files(repo: Path, base: str) -> list[str]:
    """Files changed from the merge base with `base` to the working tree, new ones too."""
    merge_base = _git(repo, "merge-base", base, "HEAD")
    tracked = _git(repo, "diff", "--name-only", merge_base).splitlines()
    untracked = _git(repo, "ls-files", "--others", "--exclude-standard").splitlines()
    return sorted({*tracked, *untracked} - {""})


def _scope(path: PurePosixPath, repo: Path) -> Path | None:
    """The folder whose tests may name a file: its app, else its root."""
    parts = path.parts
    if len(parts) < 2 or parts[0] not in ROOTS:
        return None
    if parts[0] == "apps" and len(parts) > 2:
        return repo / "apps" / parts[1]
    return repo / parts[0]


def _naming_tests(path: PurePosixPath, repo: Path) -> list[str]:
    scope = _scope(path, repo)
    if scope is None:
        return []
    names = {path.name}
    if path.suffix == ".js" and not path.name.endswith(".test.js"):
        names.add(f"{path.stem}.test.js")
    return [
        test.relative_to(repo).as_posix()
        for test in sorted(scope.rglob("test_*.py"))
        if any(name in test.read_text(encoding="utf-8") for name in names)
    ]


def _is_measured(path: PurePosixPath) -> bool:
    parts = path.parts
    return (
        len(parts) >= 4
        and parts[0] == "apps"
        and parts[2] in MEASURED
        and path.suffix == ".py"
        and not path.name.startswith("test_")
        and path.name != "__init__.py"
    )


def measured_files(files: list[str], repo: Path) -> list[str]:
    """The changed domain/usecases modules (still there) whose changed lines must be covered."""
    return sorted(f for f in files if _is_measured(PurePosixPath(f)) and (repo / f).is_file())


def _importers_tests(path: PurePosixPath, repo: Path) -> list[str]:
    """The co-located tests of the sibling modules that import `path`."""
    uses = re.compile(rf"\b{re.escape(path.stem)}\b")
    folder = repo / path.parent
    return [
        test.relative_to(repo).as_posix()
        for module in sorted(folder.glob("*.py"))
        if module.name != path.name
        and not module.name.startswith("test_")
        and (test := module.with_name(f"test_{module.name}")).is_file()
        and uses.search(module.read_text(encoding="utf-8"))
    ]


def _is_form(path: PurePosixPath) -> bool:
    return len(path.parts) == 3 and path.parts[0] == "apps" and path.name == "forms.py"


def _tests_of(path: PurePosixPath, repo: Path) -> list[str]:
    if _is_form(path):
        return [*_colocated_tests(path, repo), REACH_GATE]
    return _colocated_tests(path, repo)


def _colocated_tests(path: PurePosixPath, repo: Path) -> list[str]:
    if path.suffix != ".py":
        return _naming_tests(path, repo)
    if path.name.startswith("test_"):
        return [path.as_posix()]
    colocated = path.with_name(f"test_{path.name}")
    if (repo / colocated).is_file():
        return [colocated.as_posix()]
    return _importers_tests(path, repo) if _is_measured(path) else []


def tests_for(files: list[str], repo: Path) -> tuple[list[str], list[str]]:
    """(the sorted test files to run, the changed code files that have none)."""
    tests: set[str] = set()
    untested: list[str] = []
    for name in files:
        path = PurePosixPath(name)
        if not (repo / path).is_file():
            continue
        found = _tests_of(path, repo)
        tests.update(found)
        if not found and path.suffix in CODE and path.parts[0] in ROOTS:
            untested.append(name)
    return sorted(tests), untested


def _marker(repo: Path) -> Path:
    return Path(_git(repo, "rev-parse", "--absolute-git-dir")) / GREEN_MARKER


def changed_lines(repo: Path, base: str, files: list[str]) -> dict[str, set[int]]:
    """The line numbers each file has added or changed since the merge base with `base`."""
    merge_base = _git(repo, "merge-base", base, "HEAD")
    tracked = set(_git(repo, "ls-files", *files).splitlines()) if files else set()
    lines: dict[str, set[int]] = {}
    for name in files:
        if name not in tracked:
            count = len((repo / name).read_text(encoding="utf-8").splitlines())
            lines[name] = set(range(1, count + 1))
            continue
        diff = _git(repo, "diff", "-U0", merge_base, "--", name)
        lines[name] = {
            number
            for start, count in HUNK.findall(diff)
            for number in range(int(start), int(start) + int(count or 1))
        }
    return lines


def _covered_report(repo: Path, data_file: Path, files: list[str]) -> dict[str, FileReport]:
    """Coverage's JSON entry of each file, keyed by its path in the repo."""
    config = repo / "pyproject.toml"
    cov = coverage.Coverage(
        data_file=str(data_file),
        config_file=str(config) if config.is_file() else False,
        branch=True,
    )
    cov.load()
    out = data_file.with_name("report.json")
    absolute = {str((repo / name).resolve()): name for name in files}
    # A file no test ran is still analysed: every statement missing.
    cov.json_report(morfs=list(absolute), outfile=str(out))
    report = json.loads(out.read_text(encoding="utf-8"))["files"]
    return {absolute[str(Path(key).resolve())]: entry for key, entry in report.items()}


def uncovered_changes(
    report: dict[str, FileReport],
    changed: dict[str, set[int]],
) -> dict[str, list[str]]:
    """The changed lines (`83`) and branches (`83->85`) no test covered, per file."""
    gaps: dict[str, list[str]] = {}
    for name, lines in sorted(changed.items()):
        entry = report.get(name, {})
        missing = [str(line) for line in entry.get("missing_lines", []) if line in lines]
        missing += [
            f"{start}->{'exit' if end < 0 else end}"
            for start, end in entry.get("missing_branches", [])
            if start in lines
        ]
        if missing:
            gaps[name] = missing
    return gaps


def pytest_command(targets: list[str], measured: list[str]) -> list[str]:
    pytest = ["uv", "run", "pytest"]
    if not measured:
        return [*pytest, *targets]
    sources = sorted({PurePosixPath(f).parent.as_posix() for f in measured})
    # pytest-cov only collects; the config's fail_under (90, for all of apps
    # and core) means nothing on a few folders: the gate is `uncovered_changes`.
    collect = [f"--cov={source}" for source in sources] + ["--cov-report=", "--cov-fail-under=0"]
    return [*pytest, *collect, *targets]


def run_pytest(repo: Path) -> RunTests:
    def run(targets: list[str], measured: list[str], data_file: Path) -> int:
        env = {**os.environ, "COVERAGE_FILE": str(data_file)}
        command = pytest_command(targets, measured)
        return subprocess.run(command, cwd=repo, env=env, check=False).returncode

    return run


def tests_naming(files: list[str], repo: Path) -> list[str]:
    """Every test file under apps, core and config that names one of these modules."""
    names = [re.compile(rf"\b{re.escape(PurePosixPath(f).stem)}\b") for f in files]
    return [
        test.relative_to(repo).as_posix()
        for root in ROOTS
        if root != "scripts" and (repo / root).is_dir()
        for test in sorted((repo / root).rglob("test_*.py"))
        if any(name.search(test.read_text(encoding="utf-8")) for name in names)
    ]


def _gaps(repo: Path, base: str, measured: list[str], data_file: Path) -> dict[str, list[str]]:
    report = _covered_report(repo, data_file, measured)
    return uncovered_changes(report, changed_lines(repo, base, measured))


def _run_and_measure(
    repo: Path, base: str, targets: list[str], measured: list[str], run_tests: RunTests
) -> int:
    """Run the targets; on a changed line they leave uncovered, once more with the tests
    that name the module (a use case's view or MCP tool test often is what reaches it)."""
    with tempfile.TemporaryDirectory() as data:
        data_file = Path(data) / ".coverage"
        code = run_tests(targets, measured, data_file) if targets else 0
        gaps = _gaps(repo, base, measured, data_file) if measured and code == 0 else {}
        wider = sorted({*targets, *tests_naming(list(gaps), repo)})
        if gaps and wider != targets:
            print(f"affected tests: changed lines not covered yet; widening to {' '.join(wider)}")
            code = run_tests(wider, measured, data_file)
            gaps = _gaps(repo, base, measured, data_file) if code == 0 else {}
    if code != 0:
        print(f"affected tests: red (pytest exit {code}); fix it and run this again.")
        return code
    for name, missing in gaps.items():
        print(f"affected tests: {name}: changed and not covered: {', '.join(missing)}")
    if gaps:
        print(
            "affected tests: red: domain/usecases stay at 100% coverage; test the changed "
            "lines and branches above in the module's test_<module>.py."
        )
        return 1
    return 0


def main(argv: list[str], repo: Path, run_tests: RunTests) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main", help="branch to diff against")
    args = parser.parse_args(argv)
    marker = _marker(repo)
    marker.unlink(missing_ok=True)
    files = changed_files(repo, args.base)
    targets, untested = tests_for(files, repo)
    measured = measured_files(files, repo)
    if untested:
        print(f"affected tests: no co-located test for {' '.join(untested)}", flush=True)
    print(f"affected tests: {' '.join(targets) or '(none)'}", flush=True)
    code = _run_and_measure(repo, args.base, targets, measured, run_tests)
    if code != 0:
        return code
    if _git(repo, "status", "--porcelain"):
        print("affected tests: green, but the worktree has uncommitted changes: commit, rerun.")
        return 1
    head = _git(repo, "rev-parse", "HEAD")
    marker.write_text(head + "\n", encoding="utf-8")
    print(f"affected tests: green at {head}.")
    return 0


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    sys.exit(main(sys.argv[1:], root, run_pytest(root)))
