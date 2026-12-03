"""Stop hook for the Dev (kanbanizator) and Review (kanban-review) subagents (K279).

Wired through the `hooks:` frontmatter of `.claude/agents/kanbanizator.md` and
`.claude/agents/kanban-review.md`, where Claude Code turns `Stop` into
`SubagentStop` for that agent only. The main session, Design and Product never
run it.

Before the agent finishes, for each of its worktrees under `.claude/worktrees/`:

1. no uncommitted changes (`git status --porcelain` is empty); an untracked
   `test_*.py` under `apps/` gets its own reason (K299): a throwaway test there
   changes what a running xdist suite collects, so it belongs in the scratchpad;
2. no `runserver` process left running from it;
3. if its branch has an open PR, the PR body has the "How I proved it" and
   "How to revert" sections;
4. Dev only (`--require-affected-tests`, K318): if its branch has commits of its
   own over `origin/main`, `scripts/affected_tests.py` passed at its HEAD (the
   script leaves the SHA in the `GREEN_MARKER` file of the worktree's git dir).

Any failure blocks the stop with a reason telling the agent what to fix. A second
stop while `stop_hook_active` is true is allowed, so the agent never loops. Tool
errors (git, gh offline, ps) fail open with a warning: the hook must never trap
or crash the agent.

Which worktrees are "the agent's": the hook input `cwd` when it sits inside
`.claude/worktrees/<name>`, plus every `.claude/worktrees/<name>` the agent named
in its own tool calls (read from `agent_transcript_path`; tool results are
skipped, so `git worktree list` output does not count). `agent-*` worktrees are
skipped unless they are the agent's own `cwd`: they belong to sessions started
with worktree isolation.

Runs with the system `python3` (stdlib only, Python 3.9 compatible) so it starts
in milliseconds without the project virtualenv.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

WORKTREES_DIR = Path(".claude") / "worktrees"
ISOLATION_PREFIX = "agent-"
REQUIRED_PR_SECTIONS = ("How I proved it", "How to revert")
GREEN_MARKER = "symban-affected-tests-green"
THROWAWAY_TEST = re.compile(r"^\?\? (apps/(?:.+/)?test_[^/]*\.py)$")
TOOL_TIMEOUT_SECONDS = 10
# Forced on every git call: the worktrees come from the agent's transcript, so
# their repo-local config is not trusted, and `git status` would run a configured
# `core.fsmonitor` command (K295 review).
GIT_SAFE_CONFIG = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]


class ToolError(Exception):
    """An external tool (git, gh, ps, lsof) failed: the check fails open."""


def _run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    if args[0] == "git":
        args = ["git", *GIT_SAFE_CONFIG, *args[1:]]
    try:
        return subprocess.run(
            args,
            cwd=cwd,
            env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_LAZY_FETCH": "1"},
            capture_output=True,
            text=True,
            timeout=TOOL_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"{args[0]}: {exc}") from exc


def worktree_of(path: Path, worktrees_root: Path) -> Path | None:
    """The `.claude/worktrees/<name>` directory that contains `path`, if any."""
    try:
        relative = path.resolve().relative_to(worktrees_root.resolve())
    except ValueError:
        return None
    if not relative.parts:
        return None
    return worktrees_root / relative.parts[0]


def _tool_inputs(transcript: Path) -> list[str]:
    """The JSON text of every tool call input the agent made, from its transcript."""
    inputs: list[str] = []
    for line in transcript.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message = entry.get("message") if isinstance(entry, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                inputs.append(json.dumps(block.get("input", {})))
    return inputs


def agent_worktrees(payload: dict[str, Any], worktrees_root: Path) -> list[Path]:
    """The existing worktrees this agent worked in (see the module docstring)."""
    found: list[Path] = []
    cwd = payload.get("cwd")
    if cwd:
        own = worktree_of(Path(cwd), worktrees_root)
        if own is not None:
            found.append(own)
    transcript = payload.get("agent_transcript_path")
    if transcript and Path(transcript).is_file():
        marker = re.compile(re.escape(str(worktrees_root.resolve())) + r"/([A-Za-z0-9._-]+)")
        for text in _tool_inputs(Path(transcript)):
            for name in marker.findall(text):
                if name.startswith(ISOLATION_PREFIX):
                    continue
                candidate = worktrees_root / name
                if candidate not in found:
                    found.append(candidate)
    return [path for path in found if (path / ".git").exists()]


def dirty_files(worktree: Path) -> list[str]:
    # Every untracked file, not just its directory: a new `apps/x/test_y.py` must show.
    result = _run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=worktree)
    if result.returncode != 0:
        raise ToolError(f"git status in {worktree}: {result.stderr.strip()}")
    return [line for line in result.stdout.splitlines() if line.strip()]


def runserver_cwds() -> list[tuple[str, Path]]:
    """(pid, working directory) of every running `manage.py runserver` process."""
    listing = _run(["ps", "-axo", "pid=,command="])
    if listing.returncode != 0:
        raise ToolError(f"ps: {listing.stderr.strip()}")
    pids: list[str] = []
    for line in listing.stdout.splitlines():
        pid, _, command = line.strip().partition(" ")
        if "runserver" in command and "manage.py" in command:
            pids.append(pid)
    cwds: list[tuple[str, Path]] = []
    for pid in pids:
        # `-Fn` prints the cwd as a line starting with "n"; a process that exited
        # in between simply has no such line.
        lsof = _run(["lsof", "-a", "-p", pid, "-d", "cwd", "-Fn"])
        cwds.extend(
            (pid, Path(line[1:])) for line in lsof.stdout.splitlines() if line.startswith("n")
        )
    return cwds


def open_pr(worktree: Path) -> tuple[str, str] | None:
    """(url, body) of the open PR for the worktree's branch, or None."""
    branch = _run(["git", "branch", "--show-current"], cwd=worktree).stdout.strip()
    if not branch:
        return None
    result = _run(["gh", "pr", "view", branch, "--json", "state,url,body"], cwd=worktree)
    if result.returncode != 0:
        if "no pull requests found" in result.stderr.lower():
            return None
        raise ToolError(f"gh pr view {branch}: {result.stderr.strip()}")
    pr = json.loads(result.stdout)
    if pr.get("state") != "OPEN":
        return None
    return pr.get("url", ""), pr.get("body") or ""


def missing_sections(body: str) -> list[str]:
    """The REQUIRED_PR_SECTIONS that are not a Markdown heading in the PR body."""
    return [
        name
        for name in REQUIRED_PR_SECTIONS
        if not re.search(rf"^#{{1,6}}\s*{re.escape(name)}\b", body, re.IGNORECASE | re.MULTILINE)
    ]


def _git_output(args: list[str], worktree: Path) -> str:
    result = _run(["git", *args], cwd=worktree)
    if result.returncode != 0:
        raise ToolError(f"git {' '.join(args)} in {worktree}: {result.stderr.strip()}")
    return result.stdout.strip()


def affected_tests_problem(worktree: Path) -> str | None:
    """Why the worktree's HEAD lacks a green `scripts/affected_tests.py` run (K318)."""
    if _git_output(["rev-list", "--count", "origin/main..HEAD"], worktree) == "0":
        return None
    head = _git_output(["rev-parse", "HEAD"], worktree)
    marker = Path(_git_output(["rev-parse", "--absolute-git-dir"], worktree)) / GREEN_MARKER
    if marker.is_file() and marker.read_text(encoding="utf-8").strip() == head:
        return None
    return (
        f"{worktree} has no green run of the affected tests at its HEAD: run "
        "`uv run python scripts/affected_tests.py` in it (the tests of the files your "
        "branch changes) and fix what fails."
    )


def check_worktree(
    worktree: Path, running: list[tuple[str, Path]], worktrees_root: Path
) -> tuple[list[str], list[str]]:
    """(problems, warnings) for one worktree."""
    problems: list[str] = []
    warnings: list[str] = []
    try:
        dirty = dirty_files(worktree)
        throwaway = [m.group(1) for m in map(THROWAWAY_TEST.match, dirty) if m]
        if throwaway:
            problems.append(
                f"{worktree} has a throwaway test inside apps/ ({', '.join(throwaway)}): "
                "delete it, and write throwaway tests in your scratchpad instead, run with "
                "`uv run pytest -n 0 -c pyproject.toml --rootdir=. <scratchpad>/test_x.py` "
                "from the worktree; a test file "
                "added under apps/ changes what a running xdist suite collects."
            )
        dirty = [line for line in dirty if not THROWAWAY_TEST.match(line)]
        if dirty:
            shown = ", ".join(dirty[:5]) + (" ..." if len(dirty) > 5 else "")
            problems.append(
                f"{worktree} has uncommitted changes ({shown}): commit them on the "
                "branch, or discard what is scratch."
            )
    except ToolError as exc:
        warnings.append(f"skipped the git status check: {exc}")
    for pid, cwd in running:
        if worktree_of(cwd, worktrees_root) == worktree:
            problems.append(
                f"a runserver started from {worktree} is still running: stop it with `kill {pid}`."
            )
    try:
        pr = open_pr(worktree)
        missing = missing_sections(pr[1]) if pr is not None else []
        if pr is not None and missing:
            names = ", ".join(f"'{name}'" for name in missing)
            problems.append(
                f"the open PR {pr[0]} is missing the {names} section(s): add them to the "
                "PR body (`gh pr edit --body-file`), per .github/PULL_REQUEST_TEMPLATE.md."
            )
    except (ToolError, ValueError) as exc:
        warnings.append(f"skipped the PR check for {worktree}: {exc}")
    return problems, warnings


def check_green(worktree: Path) -> tuple[list[str], list[str]]:
    """(problems, warnings) of the Dev-only affected tests check for one worktree."""
    try:
        problem = affected_tests_problem(worktree)
    except (ToolError, OSError) as exc:
        return [], [f"skipped the affected tests check for {worktree}: {exc}"]
    return ([problem] if problem is not None else []), []


def evaluate(
    payload: dict[str, Any], worktrees_root: Path, require_green: bool = False
) -> tuple[list[str], list[str]]:
    """(problems, warnings) for the stopping agent; no problems means it may stop."""
    if payload.get("stop_hook_active"):
        return [], []
    worktrees = agent_worktrees(payload, worktrees_root)
    if not worktrees:
        return [], []
    problems: list[str] = []
    warnings: list[str] = []
    try:
        running = runserver_cwds()
    except ToolError as exc:
        running = []
        warnings.append(f"skipped the runserver check: {exc}")
    for worktree in worktrees:
        found, warned = check_worktree(worktree, running, worktrees_root)
        problems.extend(found)
        warnings.extend(warned)
        if require_green:
            found, warned = check_green(worktree)
            problems.extend(found)
            warnings.extend(warned)
    return problems, warnings


def parse_require_green(argv: list[str]) -> bool:
    """The Dev's hook passes `--require-affected-tests`; the Review's does not."""
    return "--require-affected-tests" in argv


def main(stdin: str, worktrees_root: Path, require_green: bool = False) -> str:
    """The hook's stdout: a block decision, a warning, or nothing (allow)."""
    try:
        payload = json.loads(stdin) if stdin.strip() else {}
        problems, warnings = evaluate(payload, worktrees_root, require_green)
    # Fail open on anything unexpected: a bug here must never trap the agent.
    # The error is reported to the user through systemMessage, not swallowed.
    except Exception as exc:
        return json.dumps({"systemMessage": f"subagent stop check failed open: {exc!r}"})
    output: dict[str, str] = {}
    if problems:
        output["decision"] = "block"
        output["reason"] = "Before finishing, fix:\n- " + "\n- ".join(problems)
    if warnings:
        output["systemMessage"] = "subagent stop check: " + "; ".join(warnings)
    return json.dumps(output) if output else ""


def main_checkout(script_dir: Path) -> Path:
    """The main checkout (not a worktree) of the repo that holds this script."""
    result = _run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=script_dir
    )
    if result.returncode != 0:
        raise ToolError(f"git rev-parse: {result.stderr.strip()}")
    return Path(result.stdout.strip()).parent


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    try:
        root = main_checkout(here)
    except ToolError:
        root = here.parent
    print(
        main(sys.stdin.read(), root / WORKTREES_DIR, parse_require_green(sys.argv[1:])),
        end="",
    )
