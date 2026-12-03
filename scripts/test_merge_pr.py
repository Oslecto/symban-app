"""Tests for the merge helper that refuses a main that moved after the proof (K228).

Every test runs on real temporary git repositories (a bare `origin` and a clone):
git is never mocked. Only `gh` is faked, since it talks to GitHub.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from scripts import merge_pr

pytestmark = pytest.mark.unit

PR = 7


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _commit(cwd: Path, name: str, text: str) -> str:
    (cwd / name).write_text(text)
    _git(cwd, "add", name)
    _git(cwd, "commit", "-q", "-m", f"change {name}")
    return _git(cwd, "rev-parse", "HEAD")


class FakeGh:
    """Answers `gh pr view` and records `gh pr merge`."""

    def __init__(self, head: str, state: str = "OPEN", base: str = "main"):
        self.view = {"headRefOid": head, "state": state, "baseRefName": base}
        self.merges: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        if args[:2] == ["pr", "view"]:
            return json.dumps(self.view)
        if args[:2] == ["pr", "merge"]:
            self.merges.append(args)
            return ""
        raise AssertionError(f"unexpected gh call: {args}")


class Repos:
    """`origin` (bare, holds main and the PR ref) and `work` (the reviewer's clone)."""

    def __init__(self, root: Path):
        self.origin = root / "origin.git"
        self.work = root / "work"
        self.other = root / "other"
        _git(root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        for clone in (self.work, self.other):
            _git(root, "clone", "-q", str(self.origin), str(clone))
            _git(clone, "config", "user.email", "dev@example.com")
            _git(clone, "config", "user.name", "Dev")
        self.base = _commit(self.other, "a.py", "a = 1\n")
        _git(self.other, "push", "-q", "origin", "HEAD:refs/heads/main")
        _git(self.work, "fetch", "-q", "origin")

    def open_pr(self, name: str = "pr.py", text: str = "pr = 1\n", pr: int = PR) -> str:
        """Push a PR branch off the current main; return its head."""
        _git(self.other, "fetch", "-q", "origin")
        _git(self.other, "checkout", "-q", "-B", "pr", "origin/main")
        head = _commit(self.other, name, text)
        _git(self.other, "push", "-q", "-f", "origin", f"HEAD:refs/pull/{pr}/head")
        return head

    def move_main(self, name: str = "other.py", text: str = "other = 1\n") -> str:
        """Another merge lands on main (another reviewer, in parallel)."""
        _git(self.other, "fetch", "-q", "origin")
        _git(self.other, "checkout", "-q", "-B", "next", "origin/main")
        sha = _commit(self.other, name, text)
        _git(self.other, "push", "-q", "origin", "HEAD:refs/heads/main")
        return sha

    def test_merge(self, head: str) -> str:
        """What the reviewer proves: the PR head merged with origin/main as of now."""
        _git(self.work, "fetch", "-q", "origin")
        _git(self.work, "fetch", "-q", "origin", f"refs/pull/{PR}/head")
        _git(self.work, "checkout", "-q", "--detach", "origin/main")
        _git(self.work, "merge", "-q", "--no-edit", "--no-ff", head)
        return _git(self.work, "rev-parse", "HEAD")

    def test_batch(self, heads: dict[int, str]) -> str:
        """The batch commit the reviewer proves: origin/main plus each PR, in order."""
        _git(self.work, "fetch", "-q", "origin")
        _git(self.work, "checkout", "-q", "--detach", "origin/main")
        for pr, head in heads.items():
            _git(self.work, "fetch", "-q", "origin", f"refs/pull/{pr}/head")
            _git(self.work, "merge", "-q", "--no-edit", "--no-ff", head)
        return _git(self.work, "rev-parse", "HEAD")

    def land(self, head: str) -> None:
        """What GitHub does on `gh pr merge --merge`: a merge commit on main."""
        _git(self.other, "fetch", "-q", "origin")
        _git(self.other, "checkout", "-q", "-B", "land", "origin/main")
        _git(self.other, "merge", "-q", "--no-edit", "--no-ff", head)
        _git(self.other, "push", "-q", "origin", "HEAD:refs/heads/main")

    def tree(self, rev: str) -> str:
        _git(self.work, "fetch", "-q", "origin")
        return _git(self.work, "rev-parse", f"{rev}^{{tree}}")


@pytest.fixture
def repos(tmp_path: Path) -> Repos:
    return Repos(tmp_path)


def _run(repos: Repos, gh: FakeGh, tested: str) -> int:
    return merge_pr.main([str(PR), "--tested", tested], cwd=repos.work, gh=gh)


def test_merges_when_the_tested_commit_is_the_head_and_main_did_not_move(repos: Repos) -> None:
    head = repos.open_pr()
    gh = FakeGh(head)
    _git(repos.work, "fetch", "-q", "origin", f"refs/pull/{PR}/head")

    assert _run(repos, gh, head) == 0
    assert gh.merges == [["pr", "merge", str(PR), "--merge", "--match-head-commit", head]]


def test_merges_when_the_test_merge_has_the_tree_main_will_get(repos: Repos) -> None:
    head = repos.open_pr()
    repos.move_main()
    tested = repos.test_merge(head)
    gh = FakeGh(head)

    assert _run(repos, gh, tested) == 0
    assert gh.merges == [["pr", "merge", str(PR), "--merge", "--match-head-commit", head]]


def test_refuses_when_main_moved_after_the_proof(
    repos: Repos, capsys: pytest.CaptureFixture[str]
) -> None:
    """The original mistake (K228, K360.1): the proof ran, then another PR landed."""
    head = repos.open_pr()
    tested = repos.test_merge(head)
    moved = repos.move_main()
    gh = FakeGh(head)

    assert _run(repos, gh, tested) == 1
    assert gh.merges == []
    err = capsys.readouterr().err
    assert moved[:12] in err
    assert tested[:12] in err
    assert "merge origin/main" in err
    assert "--tested" in err


def test_refuses_when_main_moved_and_the_head_itself_was_tested(repos: Repos) -> None:
    head = repos.open_pr()
    _git(repos.work, "fetch", "-q", "origin", f"refs/pull/{PR}/head")
    repos.move_main()
    gh = FakeGh(head)

    assert _run(repos, gh, head) == 1
    assert gh.merges == []


def test_refuses_when_the_pr_head_moved_after_the_proof(repos: Repos) -> None:
    head = repos.open_pr()
    tested = repos.test_merge(head)
    new_head = repos.open_pr(text="pr = 2\n")
    gh = FakeGh(new_head)

    assert _run(repos, gh, tested) == 1
    assert gh.merges == []


def test_refuses_when_the_pr_conflicts_with_main(
    repos: Repos, capsys: pytest.CaptureFixture[str]
) -> None:
    head = repos.open_pr(name="a.py", text="a = 2\n")
    tested = repos.test_merge(head)
    repos.move_main(name="a.py", text="a = 3\n")
    gh = FakeGh(head)

    assert _run(repos, gh, tested) == 1
    assert gh.merges == []
    assert "conflict" in capsys.readouterr().err


@pytest.mark.parametrize(("state", "base"), [("MERGED", "main"), ("OPEN", "develop")])
def test_refuses_a_pr_that_is_not_open_against_main(repos: Repos, state: str, base: str) -> None:
    head = repos.open_pr()
    tested = repos.test_merge(head)
    gh = FakeGh(head, state=state, base=base)

    assert _run(repos, gh, tested) == 1
    assert gh.merges == []


def test_refuses_an_unknown_tested_commit(repos: Repos) -> None:
    head = repos.open_pr()
    gh = FakeGh(head)

    assert _run(repos, gh, "0" * 40) == 1
    assert gh.merges == []


# Batch mode (K405): one proof on origin/main + PR1 + PR2 ..., then each merged in order.

PR2 = 8


class BatchGh:
    """Answers `gh pr view` per PR and lands each `gh pr merge` on origin for real."""

    def __init__(self, repos: Repos, heads: dict[int, str], fail: int | None = None):
        self.repos = repos
        self.heads = heads
        self.fail = fail
        self.after_merge: dict[int, Callable[[], object]] = {}
        self.settling: dict[int, int] = {}
        self.merges: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        pr = int(args[2])
        if args[:2] == ["pr", "view"]:
            return json.dumps(
                {"headRefOid": self.heads[pr], "state": "OPEN", "baseRefName": "main"}
            )
        if args[:2] == ["pr", "merge"]:
            self.merges.append(args)
            if pr == self.fail:
                raise merge_pr.Refused(f"`gh pr merge {pr}` failed: Head branch was modified")
            if self.settling.get(pr, 0) > 0:
                self.settling[pr] -= 1
                raise merge_pr.Refused(
                    f"`gh pr merge {pr}` failed: GraphQL: Base branch was modified."
                    " Review and try the merge again. (mergePullRequest)"
                )
            self.repos.land(self.heads[pr])
            if pr in self.after_merge:
                self.after_merge[pr]()
            return ""
        raise AssertionError(f"unexpected gh call: {args}")


def _batch(repos: Repos) -> dict[int, str]:
    return {
        PR: repos.open_pr(name="one.py", text="one = 1\n", pr=PR),
        PR2: repos.open_pr(name="two.py", text="two = 1\n", pr=PR2),
    }


def _merge_calls(heads: dict[int, str]) -> list[list[str]]:
    return [
        ["pr", "merge", str(pr), "--merge", "--match-head-commit", h] for pr, h in heads.items()
    ]


def _run_batch(repos: Repos, gh: BatchGh, tested: str) -> int:
    return merge_pr.main([*map(str, gh.heads), "--tested", tested], cwd=repos.work, gh=gh)


def test_batch_merges_every_pr_in_order_and_main_gets_the_tested_tree(
    repos: Repos, capsys: pytest.CaptureFixture[str]
) -> None:
    heads = _batch(repos)
    repos.move_main()
    tested = repos.test_batch(heads)
    gh = BatchGh(repos, heads)

    assert _run_batch(repos, gh, tested) == 0
    assert gh.merges == _merge_calls(heads)
    assert repos.tree("origin/main") == repos.tree(tested)
    out = capsys.readouterr().out
    assert f"merged PRs #{PR}, #{PR2}" in out
    assert repos.tree(tested)[:12] in out


def test_batch_refuses_when_main_moved_after_the_proof(
    repos: Repos, capsys: pytest.CaptureFixture[str]
) -> None:
    heads = _batch(repos)
    tested = repos.test_batch(heads)
    moved = repos.move_main()
    gh = BatchGh(repos, heads)

    assert _run_batch(repos, gh, tested) == 1
    assert gh.merges == []
    err = capsys.readouterr().err
    assert f"origin/main ({moved[:12]}) moved after the proof" in err
    assert "--tested" in err


def test_batch_refuses_and_names_the_pr_whose_head_changed(
    repos: Repos, capsys: pytest.CaptureFixture[str]
) -> None:
    heads = _batch(repos)
    tested = repos.test_batch(heads)
    heads[PR2] = repos.open_pr(name="two.py", text="two = 2\n", pr=PR2)
    gh = BatchGh(repos, heads)

    assert _run_batch(repos, gh, tested) == 1
    assert gh.merges == []
    err = capsys.readouterr().err
    assert f"PR #{PR2} head {heads[PR2][:12]} is not in the tested commit" in err
    assert f"PR #{PR} head" not in err


def test_batch_refuses_when_the_tested_commit_misses_a_pr(repos: Repos) -> None:
    heads = _batch(repos)
    tested = repos.test_batch({PR: heads[PR]})
    gh = BatchGh(repos, heads)

    assert _run_batch(repos, gh, tested) == 1
    assert gh.merges == []


def test_batch_refuses_and_names_the_pr_that_conflicts_with_the_ones_before(
    repos: Repos, capsys: pytest.CaptureFixture[str]
) -> None:
    heads = {
        PR: repos.open_pr(name="a.py", text="a = 2\n", pr=PR),
        PR2: repos.open_pr(name="a.py", text="a = 3\n", pr=PR2),
    }
    gh = BatchGh(repos, heads)

    assert _run_batch(repos, gh, heads[PR]) == 1
    assert gh.merges == []
    assert f"PR #{PR2}" in capsys.readouterr().err


def test_batch_refuses_a_pr_listed_twice(repos: Repos) -> None:
    heads = _batch(repos)
    tested = repos.test_batch(heads)
    gh = BatchGh(repos, heads)

    assert merge_pr.main([str(PR), str(PR), "--tested", tested], cwd=repos.work, gh=gh) == 1
    assert gh.merges == []


def test_batch_stops_at_the_first_failed_merge_and_says_what_went_in(
    repos: Repos, capsys: pytest.CaptureFixture[str]
) -> None:
    third = 9
    heads = {**_batch(repos), third: repos.open_pr(name="three.py", pr=third)}
    tested = repos.test_batch(heads)
    gh = BatchGh(repos, heads, fail=PR2)

    assert _run_batch(repos, gh, tested) == 1
    assert gh.merges == _merge_calls({PR: heads[PR], PR2: heads[PR2]})
    err = capsys.readouterr().err
    assert f"stopped at PR #{PR2}" in err
    assert f"already merged into main: #{PR}." in err
    assert f"not merged: #{PR2}, #{third}" in err


def test_batch_stops_before_a_merge_when_main_moved_between_the_merges(
    repos: Repos, capsys: pytest.CaptureFixture[str]
) -> None:
    """Another review lands a PR after #1: #2 would land on a tree nobody tested."""
    heads = _batch(repos)
    tested = repos.test_batch(heads)
    gh = BatchGh(repos, heads)
    gh.after_merge[PR] = repos.move_main

    assert _run_batch(repos, gh, tested) == 1
    assert gh.merges == _merge_calls({PR: heads[PR]})
    err = capsys.readouterr().err
    assert f"stopped at PR #{PR2}" in err
    assert "origin/main moved during the batch" in err
    assert f"already merged into main: #{PR}. not merged: #{PR2}." in err


def test_batch_retries_a_merge_github_refuses_while_main_settles(
    repos: Repos, capsys: pytest.CaptureFixture[str]
) -> None:
    """Right after #1, GitHub may answer "Base branch was modified" for #2 for a while."""
    heads = _batch(repos)
    tested = repos.test_batch(heads)
    gh = BatchGh(repos, heads)
    gh.settling[PR2] = 2
    sleeps: list[float] = []

    code = merge_pr.main(
        [str(PR), str(PR2), "--tested", tested], cwd=repos.work, gh=gh, sleep=sleeps.append
    )

    assert code == 0
    assert gh.merges == _merge_calls(heads) + _merge_calls({PR2: heads[PR2]}) * 2
    assert sleeps == list(merge_pr.SETTLE_DELAYS[:2])
    assert repos.tree("origin/main") == repos.tree(tested)
    assert f"merged PRs #{PR}, #{PR2}" in capsys.readouterr().out


def test_batch_gives_up_when_github_keeps_refusing(
    repos: Repos, capsys: pytest.CaptureFixture[str]
) -> None:
    heads = _batch(repos)
    tested = repos.test_batch(heads)
    gh = BatchGh(repos, heads)
    gh.settling[PR2] = 99
    sleeps: list[float] = []

    code = merge_pr.main(
        [str(PR), str(PR2), "--tested", tested], cwd=repos.work, gh=gh, sleep=sleeps.append
    )

    assert code == 1
    assert sleeps == list(merge_pr.SETTLE_DELAYS)
    assert len(gh.merges) == 1 + len(merge_pr.SETTLE_DELAYS) + 1
    err = capsys.readouterr().err
    assert "Base branch was modified" in err
    assert f"already merged into main: #{PR}. not merged: #{PR2}." in err


def test_batch_does_not_retry_any_other_refusal(repos: Repos) -> None:
    heads = _batch(repos)
    tested = repos.test_batch(heads)
    gh = BatchGh(repos, heads, fail=PR2)
    sleeps: list[float] = []

    code = merge_pr.main(
        [str(PR), str(PR2), "--tested", tested], cwd=repos.work, gh=gh, sleep=sleeps.append
    )

    assert code == 1
    assert sleeps == []
    assert gh.merges == _merge_calls(heads)
