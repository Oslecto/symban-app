"""Tests for the Dev/Review subagent stop hook (K279), on real temporary git repos.

The process listing (`runserver_cwds`) and GitHub (`open_pr`) are replaced at
their function boundary; git runs for real.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts import subagent_stop_check as hook

pytestmark = pytest.mark.unit


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def worktrees_root(tmp_path: Path) -> Path:
    root = tmp_path / ".claude" / "worktrees"
    root.mkdir(parents=True)
    return root


def _make_worktree(worktrees_root: Path, name: str = "k1-feature") -> Path:
    path = worktrees_root / name
    path.mkdir()
    _git(path, "init", "-q", "-b", f"feat/{name}")
    _git(path, "config", "user.email", "dev@example.com")
    _git(path, "config", "user.name", "Dev")
    (path / "README.md").write_text("hello\n")
    _git(path, "add", "README.md")
    _git(path, "commit", "-q", "-m", "init")
    return path


@pytest.fixture
def no_runserver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hook, "runserver_cwds", lambda: [])


@pytest.fixture
def no_pr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hook, "open_pr", lambda worktree: None)


def _run(payload: dict[str, object], worktrees_root: Path) -> dict[str, str]:
    out = hook.main(json.dumps(payload), worktrees_root)
    return json.loads(out) if out else {}


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_allows_a_clean_worktree(worktrees_root: Path) -> None:
    worktree = _make_worktree(worktrees_root)

    assert _run({"cwd": str(worktree)}, worktrees_root) == {}


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_blocks_a_dirty_worktree(worktrees_root: Path) -> None:
    worktree = _make_worktree(worktrees_root)
    (worktree / "scratch.py").write_text("x = 1\n")

    result = _run({"cwd": str(worktree / "README.md")}, worktrees_root)

    assert result["decision"] == "block"
    assert f"{worktree} has uncommitted changes (?? scratch.py)" in result["reason"]


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_blocks_an_untracked_test_file_under_apps(worktrees_root: Path) -> None:
    # K299: a throwaway test inside apps/ changes what xdist collects mid-run.
    worktree = _make_worktree(worktrees_root)
    (worktree / "apps" / "boards").mkdir(parents=True)
    (worktree / "apps" / "boards" / "test_zz_tmp.py").write_text("def test_x(): pass\n")

    result = _run({"cwd": str(worktree)}, worktrees_root)

    assert result["decision"] == "block"
    assert (
        f"{worktree} has a throwaway test inside apps/ (apps/boards/test_zz_tmp.py)"
        in result["reason"]
    )
    assert "--rootdir" in result["reason"]
    assert "uncommitted changes" not in result["reason"]


@pytest.mark.usefixtures("no_pr")
def test_blocks_a_runserver_left_running_in_the_worktree(
    worktrees_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _make_worktree(worktrees_root)
    elsewhere = _make_worktree(worktrees_root, "other")
    # Pids that cannot show up in pytest's tmp path (pytest-of-<user>/pytest-42xx), K358.
    monkeypatch.setattr(
        hook, "runserver_cwds", lambda: [("990041", worktree), ("990042", elsewhere)]
    )

    result = _run({"cwd": str(worktree)}, worktrees_root)

    assert result["decision"] == "block"
    assert f"from {worktree} is still running: stop it with `kill 990041`." in result["reason"]
    assert "990042" not in result["reason"]
    assert str(elsewhere) not in result["reason"]


@pytest.mark.usefixtures("no_runserver")
def test_blocks_an_open_pr_without_the_required_sections(
    worktrees_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _make_worktree(worktrees_root)
    url = "https://github.com/o/r/pull/1"
    monkeypatch.setattr(hook, "open_pr", lambda wt: (url, "## Summary\nstuff"))

    result = _run({"cwd": str(worktree)}, worktrees_root)

    assert result["decision"] == "block"
    assert (
        f"the open PR {url} is missing the 'How I proved it', 'How to revert' section(s)"
        in result["reason"]
    )


@pytest.mark.usefixtures("no_runserver")
def test_blocks_an_open_pr_with_proof_but_no_revert_section(
    worktrees_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _make_worktree(worktrees_root)
    body = "## How I proved it\n- pytest: 5 passed"
    monkeypatch.setattr(hook, "open_pr", lambda wt: ("https://x/pull/1", body))

    result = _run({"cwd": str(worktree)}, worktrees_root)

    assert "is missing the 'How to revert' section(s)" in result["reason"]


@pytest.mark.usefixtures("no_runserver")
def test_allows_an_open_pr_with_the_required_sections(
    worktrees_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _make_worktree(worktrees_root)
    body = (
        "## Summary\n\n## How I proved it\n- pytest: 5 passed\n\n### how to revert\nRevert the PR."
    )
    monkeypatch.setattr(hook, "open_pr", lambda wt: ("https://x/pull/1", body))

    assert _run({"cwd": str(worktree)}, worktrees_root) == {}


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_does_not_run_the_worktrees_fsmonitor(worktrees_root: Path) -> None:
    # The worktrees come from the transcript: their repo-local config is not
    # trusted, and `git status` would run a configured fsmonitor command.
    worktree = _make_worktree(worktrees_root)
    sentinel = worktrees_root / "pwned"
    _git(worktree, "config", "core.fsmonitor", f"touch {sentinel}")
    (worktree / "scratch.py").write_text("x = 1\n")

    result = _run({"cwd": str(worktree)}, worktrees_root)

    assert result["decision"] == "block"
    assert not sentinel.exists()


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_allows_a_second_stop_while_stop_hook_active(worktrees_root: Path) -> None:
    worktree = _make_worktree(worktrees_root)
    (worktree / "scratch.py").write_text("x = 1\n")

    assert _run({"cwd": str(worktree), "stop_hook_active": True}, worktrees_root) == {}


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_allows_an_agent_without_a_worktree(worktrees_root: Path, tmp_path: Path) -> None:
    _make_worktree(worktrees_root)
    (worktrees_root / "k1-feature" / "scratch.py").write_text("x = 1\n")

    assert _run({"cwd": str(tmp_path)}, worktrees_root) == {}


def _transcript(path: Path, tool_inputs: list[dict[str, str]], tool_result: str) -> Path:
    lines = [
        {"message": {"role": "assistant", "content": [{"type": "tool_use", "input": data}]}}
        for data in tool_inputs
    ]
    lines.append(
        {"message": {"role": "user", "content": [{"type": "tool_result", "content": tool_result}]}}
    )
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\nnot json\n")
    return path


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_finds_worktrees_named_in_the_agents_own_tool_calls(
    worktrees_root: Path, tmp_path: Path
) -> None:
    mine = _make_worktree(worktrees_root, "k2-mine")
    listed = _make_worktree(worktrees_root, "k3-listed")
    isolated = _make_worktree(worktrees_root, "agent-abc123")
    for worktree in (mine, listed, isolated):
        (worktree / "scratch.py").write_text("x = 1\n")
    root = worktrees_root.resolve()
    transcript = _transcript(
        tmp_path / "agent.jsonl",
        [{"command": f"cd {root}/k2-mine && git status"}, {"command": f"ls {root}/agent-abc123"}],
        tool_result=f"{root}/k3-listed [feat/k3]",
    )

    result = _run({"cwd": str(tmp_path), "agent_transcript_path": str(transcript)}, worktrees_root)

    assert "k2-mine has uncommitted changes" in result["reason"]
    assert "k3-listed" not in result["reason"]
    assert "agent-abc123" not in result["reason"]


@pytest.mark.usefixtures("no_pr")
def test_fails_open_with_a_warning_when_a_tool_fails(
    worktrees_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _make_worktree(worktrees_root)

    def offline() -> list[tuple[str, Path]]:
        raise hook.ToolError("ps: not found")

    monkeypatch.setattr(hook, "runserver_cwds", offline)

    result = _run({"cwd": str(worktree)}, worktrees_root)

    assert result == {
        "systemMessage": "subagent stop check: skipped the runserver check: ps: not found"
    }


def test_fails_open_on_unreadable_input(worktrees_root: Path) -> None:
    result = json.loads(hook.main("{not json", worktrees_root))

    assert "decision" not in result
    assert result["systemMessage"].startswith("subagent stop check failed open:")


def test_open_pr_ignores_a_branch_without_pr(
    worktrees_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _make_worktree(worktrees_root)
    real_run = hook._run

    def fake_run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        if args[0] == "gh":
            assert args[:4] == ["gh", "pr", "view", "feat/k1-feature"]
            return subprocess.CompletedProcess(args, 1, "", "no pull requests found for branch")
        return real_run(args, cwd)

    monkeypatch.setattr(hook, "_run", fake_run)

    assert hook.open_pr(worktree) is None


def test_open_pr_returns_the_open_pr_body(
    worktrees_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _make_worktree(worktrees_root)
    real_run = hook._run
    pr = {"state": "OPEN", "url": "https://x/pull/2", "body": "## How I proved it"}

    def fake_run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        if args[0] == "gh":
            return subprocess.CompletedProcess(args, 0, json.dumps(pr), "")
        return real_run(args, cwd)

    monkeypatch.setattr(hook, "_run", fake_run)

    assert hook.open_pr(worktree) == ("https://x/pull/2", "## How I proved it")


def test_main_checkout_is_the_repo_shared_by_its_worktrees(tmp_path: Path) -> None:
    main = tmp_path / "repo"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(
        main,
        "-c",
        "user.email=d@e.f",
        "-c",
        "user.name=D",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "i",
    )
    worktree = main / ".claude" / "worktrees" / "k1"
    _git(main, "worktree", "add", "-q", "-b", "feat/k1", str(worktree))

    assert hook.main_checkout(worktree).resolve() == main.resolve()


def _branch_off_main(worktree: Path) -> str:
    """Mark the current commit as origin/main, commit on top; return the new HEAD."""
    _git(worktree, "update-ref", "refs/remotes/origin/main", "HEAD")
    (worktree / "feature.py").write_text("x = 1\n")
    _git(worktree, "add", "feature.py")
    _git(worktree, "commit", "-q", "-m", "feature")
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=worktree, check=True, capture_output=True, text=True
    ).stdout.strip()


def _write_green_marker(worktree: Path, sha: str) -> None:
    git_dir = subprocess.run(
        ["git", "rev-parse", "--absolute-git-dir"],
        cwd=worktree,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    (Path(git_dir) / hook.GREEN_MARKER).write_text(sha + "\n")


def _run_dev(payload: dict[str, object], worktrees_root: Path) -> dict[str, str]:
    out = hook.main(json.dumps(payload), worktrees_root, require_green=True)
    return json.loads(out) if out else {}


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_dev_blocks_a_branch_without_a_green_affected_tests_run(worktrees_root: Path) -> None:
    # K318: the Dev changed a shared module and never ran the apps importing it.
    worktree = _make_worktree(worktrees_root)
    _branch_off_main(worktree)

    result = _run_dev({"cwd": str(worktree)}, worktrees_root)

    assert result["decision"] == "block"
    assert (
        f"{worktree} has no green run of the affected tests at its HEAD: run "
        "`uv run python scripts/affected_tests.py` in it" in result["reason"]
    )


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_dev_blocks_a_green_marker_from_an_older_head(worktrees_root: Path) -> None:
    worktree = _make_worktree(worktrees_root)
    older = _branch_off_main(worktree)
    _write_green_marker(worktree, older)
    (worktree / "more.py").write_text("y = 2\n")
    _git(worktree, "add", "more.py")
    _git(worktree, "commit", "-q", "-m", "more")

    result = _run_dev({"cwd": str(worktree)}, worktrees_root)

    assert "has no green run of the affected tests at its HEAD" in result["reason"]


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_dev_allows_a_green_marker_at_head(worktrees_root: Path) -> None:
    worktree = _make_worktree(worktrees_root)
    head = _branch_off_main(worktree)
    _write_green_marker(worktree, head)

    assert _run_dev({"cwd": str(worktree)}, worktrees_root) == {}


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_dev_allows_a_branch_with_no_commits_of_its_own(worktrees_root: Path) -> None:
    worktree = _make_worktree(worktrees_root)
    _git(worktree, "update-ref", "refs/remotes/origin/main", "HEAD")

    assert _run_dev({"cwd": str(worktree)}, worktrees_root) == {}


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_review_does_not_need_the_green_marker(worktrees_root: Path) -> None:
    worktree = _make_worktree(worktrees_root)
    _branch_off_main(worktree)

    assert _run({"cwd": str(worktree)}, worktrees_root) == {}


@pytest.mark.usefixtures("no_runserver", "no_pr")
def test_dev_fails_open_without_origin_main(worktrees_root: Path) -> None:
    worktree = _make_worktree(worktrees_root)

    result = _run_dev({"cwd": str(worktree)}, worktrees_root)

    assert "decision" not in result
    assert "skipped the affected tests check" in result["systemMessage"]


def test_cli_flag_turns_on_the_green_marker_check() -> None:
    assert hook.parse_require_green(["--require-affected-tests"]) is True
    assert hook.parse_require_green([]) is False
