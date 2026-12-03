"""Merge a PR only if main gets exactly the tree that was tested (K228).

    uv run python scripts/merge_pr.py <pr> --tested <commit>
    uv run python scripts/merge_pr.py <pr> <pr> ... --tested <commit>   # batch, K405

`<commit>` is what the full suite and `scripts/e2e.py run` ran on: the PR head,
or the PR merged with origin/main. With reviews in parallel, main can move
between the proof and the merge (K115.2, K360.1), and `--match-head-commit`
only pins the PR head, not the base. So, right before merging, this script:

1. reads the PR (`gh pr view`): it must be open and target `main`;
2. fetches main and the PR head;
3. computes the tree the merge will write on main
   (`git merge-tree --write-tree origin/main <head>`);
4. refuses unless it equals the tested commit's tree, saying how to fix it;
5. merges with `gh pr merge --merge --match-head-commit <head>`, so a push to
   the PR after the fetch is refused by GitHub too.

Batch mode (K405): `merge_pr.py <pr> <pr> ... --tested <commit>`, where
`<commit>` is origin/main merged with each PR in the order given. One proof
covers the batch: the script builds the same chain of merges GitHub will write
(`merge-tree`, then `commit-tree` as main + PR, and on to the next PR), refuses
unless its tree is the tested one (naming the PR whose head is not in the
tested commit, or saying main moved), merges each PR in order with
`--match-head-commit`, and before each merge checks that main's tree is still
main + the PRs merged so far (another merge landing mid-batch stops it, so
main never gets an untested combination). It retries a few times, with a short
backoff, only when GitHub answers "Base branch was modified" / "not mergeable"
right after the previous merge. It stops at the first failure saying what
already went in, and at the end checks that main's tree is the tested tree.

The tree, not the sha: a test merge redone with the same content passes, and a
test merge that resolved a conflict differently from GitHub does not.

Running `gh pr merge` directly is refused for the Dev and Review agents by the
PreToolUse hook (`scripts/git_discard_guard.py`); this script runs `gh` itself,
outside the agent's shell. A window of seconds between the fetch and the merge
remains: GitHub's merge API takes no expected base.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

BASE = "main"
Gh = Callable[[list[str]], str]
Sleep = Callable[[float], None]
# Right after a merge, GitHub recomputes the other PRs' mergeability in the background
# and may refuse the next merge for a few seconds. Retrying is safe: every attempt
# re-checks main's tree and --match-head-commit pins the head.
SETTLE_DELAYS = (2.0, 4.0, 8.0)
SETTLING_ERRORS = ("base branch was modified", "not mergeable")


class Refused(Exception):
    """The merge must not happen; the message says why and how to fix it."""


def run_gh(args: list[str]) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise Refused(f"`gh {' '.join(args)}` failed: {result.stderr.strip()}")
    return result.stdout


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)


def _rev(cwd: Path, name: str) -> str | None:
    result = _git(cwd, "rev-parse", "--verify", "--quiet", name)
    return result.stdout.strip() if result.returncode == 0 else None


def _open_pr_head(pr: int, gh: Gh) -> str:
    view = json.loads(gh(["pr", "view", str(pr), "--json", "headRefOid,baseRefName,state"]))
    if view["state"] != "OPEN" or view["baseRefName"] != BASE:
        raise Refused(
            f"PR #{pr} is {view['state']} against `{view['baseRefName']}`;"
            f" only an open PR against `{BASE}` is merged here."
        )
    return str(view["headRefOid"])


def _fetch(cwd: Path, *prs: int) -> None:
    result = _git(
        cwd, "fetch", "-q", "origin",
        f"+refs/heads/{BASE}:refs/remotes/origin/{BASE}", *(f"refs/pull/{pr}/head" for pr in prs),
    )  # fmt: skip
    if result.returncode != 0:
        raise Refused(f"git fetch failed: {result.stderr.strip()}")


def _merged_tree(cwd: Path, head: str) -> str:
    """The tree `main + head` gets; refuses on a conflict."""
    result = _git(cwd, "merge-tree", "--write-tree", f"origin/{BASE}", head)
    if result.returncode != 0:
        raise Refused(
            f"the PR head {head[:12]} has a conflict with origin/{BASE}: merge origin/{BASE}"
            " into the PR branch, resolve it, push, prove it again and rerun with the new"
            " --tested."
        )
    return result.stdout.splitlines()[0]


def check(pr: int, tested: str, *, cwd: Path, gh: Gh) -> str:
    """The PR head to merge with, or `Refused`."""
    head = _open_pr_head(pr, gh)
    _fetch(cwd, pr)
    tested_tree = _rev(cwd, f"{tested}^{{tree}}")
    if tested_tree is None:
        raise Refused(f"the tested commit {tested} is not in this repository.")
    if _rev(cwd, f"{head}^{{commit}}") is None:
        raise Refused(f"the PR head {head} was not fetched.")
    if _merged_tree(cwd, head) != tested_tree:
        main_now = _rev(cwd, f"origin/{BASE}") or "?"
        raise Refused(
            f"main would not get what was tested. origin/{BASE} is now {main_now[:12]},"
            f" the PR head is {head[:12]}, and you tested {tested[:12]}: the merge would"
            f" write a different tree. Fix: merge origin/{BASE} into the tested PR head"
            " again, run the full suite and `scripts/e2e.py run` on that commit, and rerun"
            " this script with --tested <that commit>."
        )
    return head


def _is_ancestor(cwd: Path, commit: str, of: str) -> bool:
    return _git(cwd, "merge-base", "--is-ancestor", commit, of).returncode == 0


def _batch_trees(cwd: Path, heads: dict[int, str]) -> list[str]:
    """The tree main has after GitHub merges each PR, in order; refuses on a conflict."""
    base = f"origin/{BASE}"
    trees: list[str] = []
    for pr, head in heads.items():
        result = _git(cwd, "merge-tree", "--write-tree", base, head)
        if result.returncode != 0:
            raise Refused(
                f"PR #{pr} (head {head[:12]}) has a conflict with origin/{BASE} plus the PRs"
                " before it in the batch: take it out of the batch, or merge them into it,"
                " and prove the new batch."
            )
        tree = result.stdout.splitlines()[0]
        trees.append(tree)
        # A throwaway merge commit (main + PR), so the next PR merges onto it with the
        # same merge base GitHub's merge commit will give it.
        base = _git(
            cwd, "-c", "user.name=merge_pr", "-c", "user.email=merge_pr@localhost",
            "commit-tree", tree, "-p", base, "-p", head, "-m", f"batch: PR #{pr}",
        ).stdout.strip()  # fmt: skip
    return trees


def _batch_mismatch(cwd: Path, heads: dict[int, str], tested: str) -> str:
    """Why the batch tree is not the tested one, naming what changed."""
    main_now = _rev(cwd, f"origin/{BASE}") or "?"
    reasons = [
        f"PR #{pr} head {head[:12]} is not in the tested commit (pushed after the proof?)"
        for pr, head in heads.items()
        if not _is_ancestor(cwd, head, tested)
    ]
    if not _is_ancestor(cwd, main_now, tested):
        reasons.append(f"origin/{BASE} ({main_now[:12]}) moved after the proof")
    if not reasons:
        reasons.append("the tested commit has other changes, or the PRs in another order")
    order = " + ".join(f"#{pr}" for pr in heads)
    return (
        f"main would not get what was tested ({tested[:12]}): {'; '.join(reasons)}."
        f" Fix: build origin/{BASE} + {order} again, in this order, run the full suite"
        " and both e2e runs on that commit, and rerun this script with --tested"
        " <that commit>."
    )


def check_batch(
    prs: Sequence[int], tested: str, *, cwd: Path, gh: Gh
) -> list[tuple[int, str, str]]:
    """`(pr, head, main's tree before its merge)` for each PR, in order, or `Refused`."""
    if len(set(prs)) != len(prs):
        raise Refused(f"a PR is listed twice in {' '.join(map(str, prs))}.")
    heads = {pr: _open_pr_head(pr, gh) for pr in prs}
    _fetch(cwd, *prs)
    tested_tree = _rev(cwd, f"{tested}^{{tree}}")
    if tested_tree is None:
        raise Refused(f"the tested commit {tested} is not in this repository.")
    for pr, head in heads.items():
        if _rev(cwd, f"{head}^{{commit}}") is None:
            raise Refused(f"PR #{pr} head {head} was not fetched.")
    trees = _batch_trees(cwd, heads)
    if trees[-1] != tested_tree:
        raise Refused(_batch_mismatch(cwd, heads, tested))
    befores = [_rev(cwd, f"origin/{BASE}^{{tree}}") or "?", *trees[:-1]]
    return [(pr, head, before) for (pr, head), before in zip(heads.items(), befores, strict=True)]


def _merge_step(pr: int, head: str, main_tree: str, *, cwd: Path, gh: Gh, sleep: Sleep) -> None:
    """Merge one PR of the batch onto main as tested so far, or `Refused`."""
    for delay in (*SETTLE_DELAYS, None):
        _fetch(cwd)
        if _rev(cwd, f"origin/{BASE}^{{tree}}") != main_tree:
            main_now = _rev(cwd, f"origin/{BASE}") or "?"
            raise Refused(
                f"origin/{BASE} moved during the batch (now {main_now[:12]}): it is not main"
                " plus the PRs merged so far, so this PR would land on a tree nobody tested."
            )
        try:
            print(gh(["pr", "merge", str(pr), "--merge", "--match-head-commit", head]), end="")
            return
        except Refused as exc:
            if delay is None or not any(e in str(exc).lower() for e in SETTLING_ERRORS):
                raise
            print(f"merge_pr: PR #{pr}: GitHub not ready, retrying in {delay:g}s.")
            sleep(delay)


def _merge_batch(
    steps: list[tuple[int, str, str]], tested: str, *, cwd: Path, gh: Gh, sleep: Sleep
) -> int:
    merged: list[int] = []
    for pr, head, main_tree in steps:
        try:
            _merge_step(pr, head, main_tree, cwd=cwd, gh=gh, sleep=sleep)
        except Refused as exc:
            went_in = ", ".join(f"#{p}" for p in merged) or "none"
            left = ", ".join(f"#{p}" for p, _, _ in steps[len(merged) :])
            print(
                f"merge_pr: stopped at PR #{pr}: {exc}\n"
                f"merge_pr: already merged into main: {went_in}. not merged: {left}."
                " main now has only the PRs already merged: prove main before merging the rest.",
                file=sys.stderr,
            )
            return 1
        merged.append(pr)
    _fetch(cwd)
    names = ", ".join(f"#{pr}" for pr in merged)
    main_now = _rev(cwd, f"origin/{BASE}") or "?"
    main_tree = _rev(cwd, f"origin/{BASE}^{{tree}}") or "?"
    tested_tree = _rev(cwd, f"{tested}^{{tree}}") or "?"
    if main_tree != tested_tree:
        print(
            f"merge_pr: merged PRs {names}, but main's tree {main_tree[:12]} (main"
            f" {main_now[:12]}) is not the tested tree {tested_tree[:12]}: something else"
            " landed on main between the merges. Run the full suite and e2e on main now.",
            file=sys.stderr,
        )
        return 1
    print(
        f"merge_pr: merged PRs {names} (tested {tested[:12]}); main is {main_now[:12]}"
        f" with the tested tree {tested_tree[:12]}."
    )
    return 0


def main(argv: Sequence[str], *, cwd: Path, gh: Gh = run_gh, sleep: Sleep = time.sleep) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pr", type=int, nargs="+", help="one PR, or a batch in merge order")
    parser.add_argument("--tested", required=True, help="the commit the full suite ran on")
    args = parser.parse_args(argv)
    if len(args.pr) > 1:
        try:
            steps = check_batch(args.pr, args.tested, cwd=cwd, gh=gh)
        except Refused as exc:
            print(f"merge_pr: refused: {exc}", file=sys.stderr)
            return 1
        return _merge_batch(steps, args.tested, cwd=cwd, gh=gh, sleep=sleep)
    pr = args.pr[0]
    try:
        head = check(pr, args.tested, cwd=cwd, gh=gh)
        print(gh(["pr", "merge", str(pr), "--merge", "--match-head-commit", head]), end="")
    except Refused as exc:
        print(f"merge_pr: refused: {exc}", file=sys.stderr)
        return 1
    print(f"merge_pr: merged PR #{pr} (head {head[:12]}, tested {args.tested[:12]}).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], cwd=Path.cwd()))
