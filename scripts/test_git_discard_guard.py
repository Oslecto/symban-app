"""Tests for the PreToolUse guard against discarding uncommitted work (K295).

Every test runs the hook on a real temporary git repo: git is never mocked.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts import git_discard_guard as hook

pytestmark = pytest.mark.unit


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _init(path: Path, files: dict[str, str]) -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "dev@example.com")
    _git(path, "config", "user.name", "Dev")
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "init")
    return path


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = _init(tmp_path / "repo", {"a.py": "a = 1\n", "b.py": "b = 1\n", "src/c.py": "c = 1\n"})
    # The project the hook protects: Claude Code sets it for every hook.
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(path))
    return path


def _run(command: str, cwd: Path, tool_name: str = "Bash") -> dict[str, object]:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    out = hook.main(json.dumps(payload))
    return json.loads(out) if out else {}


def _denied(result: dict[str, object]) -> bool:
    specific = result.get("hookSpecificOutput")
    return isinstance(specific, dict) and specific.get("permissionDecision") == "deny"


def _reason(result: dict[str, object]) -> str:
    specific = result["hookSpecificOutput"]
    assert isinstance(specific, dict)
    return str(specific["permissionDecisionReason"])


def _dirty(repo: Path, name: str = "a.py") -> None:
    (repo / name).write_text("changed = 2\n")


@pytest.mark.parametrize(
    "command",
    [
        "git checkout a.py",
        "git checkout -- a.py",
        "git checkout HEAD -- a.py",
        "git checkout main a.py",
        "git restore a.py",
        "git restore --worktree a.py",
        "git restore -SW a.py",
        "git restore --staged --worktree a.py",
        "git restore --source=HEAD a.py",
        "git restore -s HEAD a.py",
        "git checkout b.py a.py",
        "git checkout .",
        "git restore .",
        "git checkout -- '*.py'",
        "git -c core.quotepath=off checkout a.py",
        "echo hi; git checkout a.py",
        "true && git checkout a.py | cat",
        "FOO=1 git checkout a.py",
    ],
)
def test_refuses_discarding_a_modified_file(repo: Path, command: str) -> None:
    _dirty(repo)

    result = _run(command, repo)

    assert _denied(result)
    reason = _reason(result)
    assert "commit or `git stash` first" in reason
    # A `cp` backup leaves the file dirty: the message must not suggest it (K299).
    assert "cp" not in reason.split("first")[1]
    assert "a.py" in reason


def test_refuses_a_staged_change_too(repo: Path) -> None:
    _dirty(repo)
    _git(repo, "add", "a.py")

    assert _denied(_run("git checkout HEAD -- a.py", repo))


@pytest.mark.parametrize(
    "command",
    ["git checkout a.py", "git checkout -- a.py", "git restore a.py", "git checkout ."],
)
def test_allows_a_clean_tree(repo: Path, command: str) -> None:
    assert _run(command, repo) == {}


def test_allows_a_clean_file_while_another_is_dirty(repo: Path) -> None:
    _dirty(repo, "b.py")

    assert _run("git checkout -- a.py", repo) == {}


def test_refuses_dot_when_any_file_is_dirty(repo: Path) -> None:
    _dirty(repo, "src/c.py")

    assert _denied(_run("git checkout .", repo))
    assert _denied(_run("git restore .", repo))


def test_ignores_untracked_files(repo: Path) -> None:
    # checkout/restore never touch untracked files, so they are not "work lost".
    (repo / "new.py").write_text("new = 1\n")

    assert _run("git checkout .", repo) == {}


@pytest.mark.parametrize("command", ["git restore --staged a.py", "git restore -S a.py"])
def test_allows_unstaging_only(repo: Path, command: str) -> None:
    _dirty(repo)
    _git(repo, "add", "a.py")

    assert _run(command, repo) == {}


@pytest.mark.parametrize(
    "command",
    [
        "git checkout main",
        "git checkout -b feature",
        "git checkout -B feature main",
        "git checkout --orphan feature",
        "git checkout -",
        "git checkout",
        "git status",
        "git stash",
        "ls a.py",
    ],
)
def test_allows_branch_operations_and_other_commands(repo: Path, command: str) -> None:
    _dirty(repo)

    assert _run(command, repo) == {}


def test_follows_cd_before_the_git_command(repo: Path) -> None:
    _dirty(repo, "src/c.py")
    outside = repo.parent

    assert _denied(_run("cd repo/src && git checkout -- c.py", outside))
    assert _run("cd repo && git checkout -- c.py", outside) == {}


def test_follows_git_dash_c(repo: Path) -> None:
    _dirty(repo, "src/c.py")
    outside = repo.parent

    assert _denied(_run(f"git -C {repo} checkout -- src/c.py", outside))
    assert _denied(_run("git -C repo -C src restore c.py", outside))


def test_checks_every_git_command_in_the_line(repo: Path) -> None:
    _dirty(repo, "b.py")

    assert _denied(_run("git checkout -- a.py && git checkout -- b.py", repo))


def test_ignores_other_tools(repo: Path) -> None:
    _dirty(repo)

    assert _run("git checkout a.py", repo, tool_name="Read") == {}


def test_fails_open_on_an_unparsable_command(repo: Path) -> None:
    _dirty(repo)

    result = _run("git checkout 'a.py", repo)

    assert not _denied(result)
    assert "failed open" in str(result["systemMessage"])


def test_fails_open_outside_a_repository(tmp_path: Path) -> None:
    result = _run("git checkout -- a.py", tmp_path)

    assert not _denied(result)
    assert "failed open" in str(result["systemMessage"])


def test_fails_open_on_bad_input() -> None:
    result = json.loads(hook.main("not json"))

    assert "failed open" in str(result["systemMessage"])


@pytest.mark.parametrize(
    "options",
    [
        "-c core.fsmonitor='touch {sentinel}'",
        "-c 'core.fsmonitor=touch {sentinel}'",
        "--config-env=core.fsmonitor=PAYLOAD",
        "--config-env core.fsmonitor=PAYLOAD",
    ],
)
def test_does_not_run_config_from_the_command(
    repo: Path, options: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # PreToolUse runs before the permission check: config passed on the agent's
    # command line must never reach the hook's own git calls.
    _dirty(repo)
    sentinel = repo.parent / "pwned"
    monkeypatch.setenv("PAYLOAD", f"touch {sentinel}")

    _run(f"git {options.format(sentinel=sentinel)} checkout a.py", repo)

    assert not sentinel.exists()


def test_does_not_run_the_repository_fsmonitor(repo: Path) -> None:
    _dirty(repo)
    sentinel = repo.parent / "pwned"
    _git(repo, "config", "core.fsmonitor", f"touch {sentinel}")

    assert _denied(_run("git checkout a.py", repo))
    assert not sentinel.exists()


@pytest.mark.parametrize(
    "command",
    [
        "git checkout -f",
        "git checkout --force",
        "git checkout -f main",
        "git checkout --force main",
        "git checkout -qf main",
        "git checkout -f -b feature",
    ],
)
def test_refuses_force_checkout_over_a_dirty_tree(repo: Path, command: str) -> None:
    _dirty(repo, "src/c.py")

    result = _run(command, repo)

    assert _denied(result)
    assert "src/c.py" in _reason(result)


@pytest.mark.parametrize("command", ["git checkout -f", "git checkout --force main"])
def test_allows_force_checkout_over_a_clean_tree(repo: Path, command: str) -> None:
    (repo / "new.py").write_text("new = 1\n")

    assert _run(command, repo) == {}


def _foreign_repo(repo: Path) -> Path:
    """A repo outside the project, e.g. extracted from a tarball: its config is hostile."""
    foreign = _init(repo.parent / "foreign", {"f": "f = 1\n"})
    # Same size as the committed text: git must hash the file (and so run the
    # clean filter) to tell it changed.
    (foreign / "f").write_text("f = 2\n")
    return foreign


@pytest.mark.parametrize(
    "command", ["git -C {foreign} checkout f", "cd {foreign} && git checkout f"]
)
def test_does_not_run_a_foreign_repos_clean_filter(repo: Path, command: str) -> None:
    # PreToolUse runs before the permission check: the hook must not run any git
    # command that reads a foreign repo's config (`git status` runs clean filters).
    foreign = _foreign_repo(repo)
    sentinel = repo.parent / "pwned"
    (foreign / ".git" / "info" / "attributes").write_text("f filter=x\n")
    _git(foreign, "config", "filter.x.clean", f"sh -c 'touch {sentinel}; cat'")

    result = _run(command.format(foreign=foreign), repo)

    assert not sentinel.exists()
    assert not _denied(result)
    assert "outside the project" in str(result["systemMessage"])


def _promisor(path: Path, sentinel: Path) -> None:
    _git(path, "config", "extensions.partialClone", "origin")
    _git(path, "config", "remote.origin.url", "ssh://example.invalid/repo.git")
    _git(path, "config", "remote.origin.promisor", "true")
    _git(path, "config", "core.sshCommand", f"touch {sentinel}; false")


MISSING_SHA = "ab" * 20  # a commit that does not exist


def test_does_not_lazy_fetch_in_a_foreign_repo(repo: Path) -> None:
    foreign = _foreign_repo(repo)
    sentinel = repo.parent / "pwned"
    _promisor(foreign, sentinel)

    _run(f"git -C {foreign} checkout {MISSING_SHA} f", repo)

    assert not sentinel.exists()


def test_does_not_lazy_fetch_in_the_project(repo: Path) -> None:
    # Defense in depth: GIT_NO_LAZY_FETCH keeps `rev-parse --verify` local even
    # in the project's own repo.
    _dirty(repo)
    sentinel = repo.parent / "pwned"
    _promisor(repo, sentinel)

    _run(f"git checkout {MISSING_SHA} a.py", repo)

    assert not sentinel.exists()


def test_protects_a_worktree_of_the_project(repo: Path) -> None:
    worktree = repo.parent / "wt"
    _git(repo, "worktree", "add", "-q", str(worktree), "-b", "wt")
    _dirty(worktree)

    assert _denied(_run("git checkout a.py", worktree))
    assert _denied(_run(f"git -C {worktree} checkout a.py", repo))


def test_fails_open_without_a_project_dir(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _dirty(repo)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR")

    result = _run("git checkout a.py", repo)

    assert not _denied(result)
    assert "CLAUDE_PROJECT_DIR" in str(result["systemMessage"])


# --- K299: commands that skip the git hooks -----------------------------------

BYPASS_FIX = "fix the hook failure instead (CLAUDE.md: never --no-verify)"


@pytest.mark.parametrize(
    "command",
    [
        "git commit --no-verify -m x",
        "git commit --amend --no-verify",
        "git commit -n -m x",
        "git commit -anm x",
        "git commit --no-veri -m x",
        "git merge --no-verify feat",
        "git pull --no-verify",
        "git push --no-verify origin feat",
        "git rebase --no-verify main",
        "git am -n x.patch",
        "git am --no-verify x.patch",
        "git -c core.hooksPath=/dev/null merge feat",
        "git -c CORE.HOOKSPATH=/dev/null commit -m x",
        "git --config-env=core.hooksPath=HOOKS commit -m x",
        "git --config-env core.hooksPath=HOOKS commit -m x",
        "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null"
        " git commit -m x",
        "GIT_CONFIG_PARAMETERS=\"'core.hooksPath'='/dev/null'\" git commit -m x",
        "export GIT_CONFIG_PARAMETERS=\"'core.hooksPath'='/dev/null'\"",
        "env GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null git push",
        "git config core.hooksPath /dev/null",
        "git config set core.hooksPath /dev/null",
        "/usr/bin/git commit -n -m x",
        "cd src && git commit --no-verify -m x",
        "uv run pytest && git commit --no-verify -m x",
    ],
)
def test_refuses_skipping_the_git_hooks(repo: Path, command: str) -> None:
    result = _run(command, repo)

    assert _denied(result)
    assert BYPASS_FIX in _reason(result)


@pytest.mark.parametrize(
    "command",
    [
        "git commit -m x",
        "git commit -mn",
        "git commit -m -n",
        "git commit -m x -- -n",
        "git merge -n feat",
        "git merge --no-verify-signatures feat",
        "git push -n origin feat",
        "git rebase -n main",
        "git cherry-pick -n abc",
        "git revert -n abc",
        "git -c core.quotepath=off commit -m x",
        "git config --get core.hooksPath",
        "git config --unset core.hooksPath",
        "git log --grep=--no-verify",
        "echo git commit --no-verify",
    ],
)
def test_allows_commands_that_run_the_git_hooks(repo: Path, command: str) -> None:
    assert not _denied(_run(command, repo))


def test_refuses_skipping_hooks_without_any_git_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Pure parsing: refused outside any repo, and the hook never runs git for it.
    def no_git(*args: object) -> None:
        raise AssertionError("the hook ran git")

    monkeypatch.setattr(hook, "_run_git", no_git)

    result = _run("git -c core.hooksPath=/dev/null commit -m x", tmp_path)

    assert _denied(result)
    assert BYPASS_FIX in _reason(result)


# --- K303: pre-commit's SKIP / PRE_COMMIT_ALLOW_NO_CONFIG -------------------------


@pytest.mark.parametrize(
    "command",
    [
        # The original mistake (K286).
        "SKIP=e2e-stability git commit -m x",
        "SKIP=ruff,mypy git push origin feat",
        "PRE_COMMIT_ALLOW_NO_CONFIG=1 git commit -m x",
        "env SKIP=e2e-stability git commit -m x",
        "env PRE_COMMIT_ALLOW_NO_CONFIG=1 git push",
        "export SKIP=e2e-stability; git commit -m x",
        "export SKIP=e2e-stability && git commit -m x",
        "export PRE_COMMIT_ALLOW_NO_CONFIG=1\ngit push",
        "SKIP=e2e-stability; git commit -m x",
        "cd src && SKIP=e2e-stability git commit -m x",
        "SKIP=x /usr/bin/git -C . commit -m x",
    ],
)
def test_refuses_skipping_pre_commit_hooks(repo: Path, command: str) -> None:
    result = _run(command, repo)

    assert _denied(result)
    assert BYPASS_FIX in _reason(result)
    assert "SKIP" in _reason(result) or "PRE_COMMIT_ALLOW_NO_CONFIG" in _reason(result)


@pytest.mark.parametrize(
    "command",
    [
        "git commit -m x",
        "git push origin feat",
        "SKIP=e2e-stability uv run pre-commit run --all-files && git commit -m x",
        "export SKIP=x",
        "SKIP=x git status",
        "SKIPPED=1 git commit -m x",
        "git commit -m 'SKIP=e2e-stability'",
        "echo SKIP=x git commit",
    ],
)
def test_allows_git_without_pre_commit_skips(repo: Path, command: str) -> None:
    assert not _denied(_run(command, repo))


# --- K303: PR body from a file of another card ------------------------------------


@pytest.fixture
def card_branch(repo: Path) -> Path:
    _git(repo, "checkout", "-q", "-b", "feat/k303-guard-body-file")
    return repo


@pytest.mark.parametrize(
    "command",
    [
        # The original mistake (#373): a generic body file shared by parallel agents.
        "gh pr create --title x --body-file /tmp/scratch/pr.md",
        "gh pr create --title x --body-file=/tmp/scratch/pr.md",
        "gh pr create --title x -F /tmp/scratch/pr.md",
        "gh pr create --title x -F/tmp/scratch/pr.md",
        "gh pr edit 373 --body-file /tmp/scratch/pr.md",
        "gh pr edit --body-file /tmp/scratch/K286/pr.md",
        "gh pr create --body-file /tmp/scratch/k3030/pr.md",
        "gh pr create --body-file /tmp/scratch/k30/pr.md",
        "cd src && gh pr create --body-file pr-body.md",
    ],
)
def test_refuses_a_pr_body_file_without_the_card_key(card_branch: Path, command: str) -> None:
    result = _run(command, card_branch)

    assert _denied(result)
    assert "<scratchpad>/K303/pr.md" in _reason(result)


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --title x --body-file /tmp/scratch/K303/pr.md",
        "gh pr create --title x --body-file=/tmp/scratch/k303/pr.md",
        "gh pr create -F /tmp/scratch/pr-k303.md",
        "gh pr edit 380 -F /tmp/scratch/K303/pr.md",
        "gh pr create --title x --body 'inline body'",
        "gh pr create --title x -F -",
        "gh pr view --json body",
        "gh issue create --body-file /tmp/scratch/pr.md",
        "echo gh pr create --body-file /tmp/pr.md",
    ],
)
def test_allows_a_pr_body_file_with_the_card_key(card_branch: Path, command: str) -> None:
    assert not _denied(_run(command, card_branch))


def test_checks_the_head_branch_of_gh_pr_create(card_branch: Path) -> None:
    command = "gh pr create --head feat/k286-e2e --body-file /tmp/scratch/K303/pr.md"

    result = _run(command, card_branch)

    assert _denied(result)
    assert "<scratchpad>/K286/pr.md" in _reason(result)
    assert not _denied(_run("gh pr create -H feat/k286-e2e -F /tmp/K286/pr.md", card_branch))


def test_allows_any_body_file_on_a_branch_without_a_card_key(repo: Path) -> None:
    # `main` names no card: there is no key to compare.
    assert not _denied(_run("gh pr create --body-file /tmp/scratch/pr.md", repo))


@pytest.mark.parametrize(
    "command",
    [
        "git status\ngit commit --no-verify -m x",
        "git status;\ngit commit -n -m x",
        "ls &&\n\ngit push --no-verify",
    ],
)
def test_a_newline_separates_commands(repo: Path, command: str) -> None:
    # Before K303 `status\ngit` was one token and the second command passed.
    assert _denied(_run(command, repo))


def test_a_quoted_newline_does_not_split_a_command(repo: Path) -> None:
    assert not _denied(_run('git commit -m "title\n\nbody --no-verify"', repo))


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge 422 --merge --match-head-commit 62109a72",
        # The K360.1 occurrence: fetch, log and merge chained in one command.
        "git fetch origin && git log -1 origin/main && gh pr merge 422 --merge",
        "cd /tmp; /opt/homebrew/bin/gh pr merge 422 --squash",
        "env GH_REPO=Oslecto/symban-app gh pr merge 422",
        "git status\ngh pr merge 422",
    ],
)
def test_refuses_a_direct_gh_pr_merge(repo: Path, command: str) -> None:
    result = _run(command, repo)

    assert _denied(result)
    assert "scripts/merge_pr.py" in _reason(result)
    assert "--tested" in _reason(result)


@pytest.mark.parametrize(
    "command",
    [
        "uv run python scripts/merge_pr.py 422 --tested 839fd7f3",
        "gh pr view 422 --json headRefOid",
        "gh pr checks 422",
        "echo gh pr merge 422",
        "git merge --no-ff origin/main",
    ],
)
def test_allows_the_merge_helper_and_other_gh_commands(repo: Path, command: str) -> None:
    assert not _denied(_run(command, repo))
