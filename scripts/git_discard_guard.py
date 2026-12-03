"""PreToolUse hook: refuse git commands that discard uncommitted work (K295)
or skip the git hooks (K299, K303), a PR body read from another card's file
(K303), and a `gh pr merge` that skips `scripts/merge_pr.py` (K228).

Wired through the `hooks:` frontmatter of `.claude/agents/kanbanizator.md` and
`.claude/agents/kanban-review.md` (PreToolUse, matcher Bash), next to the K279
stop hook. It runs only for those agents.

The original mistake (K270): `git checkout <file>` to undo a manual mutation also
wiped the uncommitted implementation of that file. The hook refuses:

- `git checkout [--] <path>...` and `git checkout <ref> -- <path>...`;
- `git restore <path>...` unless it only touches the index (`--staged` without
  `--worktree`);
- `git checkout -f|--force` (with or without a branch), checked against the
  whole tree (`:/`);

when `git status --porcelain` reports a tracked change under those paths
(including `.` and globs). Untracked files do not count: these commands never
touch them. Branch switches without `--force` (`git checkout main`, `-b`, `-B`,
`--orphan`) pass.

PreToolUse runs before the permission check, so the hook's own git calls must
never run anything the agent's command line or a foreign repo asks for:

- Trust boundary: the first (and, outside the project, only) git call on the
  target is `rev-parse --git-common-dir`, which runs no fsmonitor, filter or
  fetch. If its common dir differs from the project's (`$CLAUDE_PROJECT_DIR`),
  the hook makes no other git call and allows the command: `git status` would
  run that repo's clean filters, `rev-parse --verify` its lazy fetch. The
  project's worktrees share its common dir, so they stay protected. A hostile
  config in the project's own repo is out of scope: it is the user's repo, and
  the agent's own git commands run there all the time.
- Only the options that pick the repository (`-C`, `--git-dir`, `--work-tree`,
  `--namespace`) are forwarded, never `-c`, `--config-env`, `--exec-path`.
- Every call forces `core.fsmonitor=false` and `core.hooksPath=/dev/null`
  (command-line config beats the repo's), `GIT_CONFIG_NOSYSTEM=1` and
  `GIT_NO_LAZY_FETCH=1`.

The command line is split with `shlex` on `&&`, `||`, `;`, `|` and newlines; a
`cd <dir>` earlier in the line and `git -C <dir>` move the directory the check
runs in. Tool errors (unparsable command, git missing, not a repository) fail open
with a `systemMessage`: the hook must never trap the agent.

Skipping the git hooks (K299) is refused by parsing alone, before any git call
and in any repository: `--no-verify` (or an abbreviation git accepts) on
commit/merge/pull/push/rebase/am/cherry-pick/revert, `-n` where it means
`--no-verify` (commit and am only: it is `--no-stat` for merge/rebase, `--dry-run`
for push, `--no-commit` for cherry-pick/revert), and setting `core.hooksPath`
through `git -c`, `--config-env`, `GIT_CONFIG_KEY_<n>`/`GIT_CONFIG_PARAMETERS` or
`git config`. The fix is the hook failure, never the hook (CLAUDE.md).
pre-commit's own switches are refused the same way (K303): `SKIP=...` or
`PRE_COMMIT_ALLOW_NO_CONFIG=...` before one of those git subcommands, as a prefix,
through `env`, or set earlier in the line (`export SKIP=...; git commit`).

PR body files (K303): parallel agents share the scratchpad, and a generic `pr.md`
was overwritten, so a PR was opened with another PR's body (#373). `gh pr
create|edit --body-file X` (or `-F X`) is refused when the path X does not contain
the card key of the branch (`feat/k303-...` needs `k303`, any case): the head
branch (`--head`/`-H`) for create, else the current branch. A branch without a
`k<n>` key, a body from stdin (`-F -`) or `--body` pass.

Runs with the system `python3` (stdlib only, Python 3.9 compatible).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

TOOL_TIMEOUT_SECONDS = 10
# shlex joins a run of these into one token (`;\n`, `&&\n`): any run separates.
PUNCTUATION = ";&|()\n"
# Global git options that take their value as the next argument.
GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
# The only global options the hook forwards to its own git calls: they choose the
# repository and cannot make git execute anything.
FORWARDED_OPTIONS = {"-C", "--git-dir", "--work-tree", "--namespace"}
# Forced on every git call of the hook, whatever the command or the repo config says.
SAFE_CONFIG = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
SAFE_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_LAZY_FETCH": "1"}
BRANCH_CREATING = {"-b", "-B", "--orphan"}
CHECKOUT_VALUE_OPTIONS = BRANCH_CREATING | {"--pathspec-from-file"}
RESTORE_VALUE_OPTIONS = {"-s", "--source", "--pathspec-from-file"}
# Only a commit or a stash clears `git status`: a `cp` backup leaves the file dirty
# and the command stays refused (K299).
FIX = "commit or `git stash` first"
BYPASS_FIX = "fix the hook failure instead (CLAUDE.md: never --no-verify)"
HOOKS_PATH = "core.hookspath"
NO_VERIFY = "--no-verify"
# Shortest abbreviation git can accept: `--no-ver` is ambiguous with `--no-verbose`.
NO_VERIFY_MIN_ABBREV = len("--no-veri")
VERIFYING_SUBCOMMANDS = {
    "commit", "merge", "pull", "push", "rebase", "am", "cherry-pick", "revert"
}  # fmt: skip
# Subcommands where `-n` means `--no-verify`, and their short options whose value
# follows (attached, or as the next argument when last in the cluster).
SHORT_NO_VERIFY = {"commit": "mFcCtSu", "am": "CpS"}
# Environment variables that make pre-commit skip hooks (K303).
PRE_COMMIT_SKIP_VARS = {"SKIP", "PRE_COMMIT_ALLOW_NO_CONFIG"}
GH_PR_BODY_SUBCOMMANDS = {"create", "edit"}
CARD_KEY = re.compile(r"(?<![a-z0-9])k[0-9]+", re.IGNORECASE)


class ToolError(Exception):
    """git failed or the command could not be read: the check fails open."""


def _run_git(cwd: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *SAFE_CONFIG, *args],
            cwd=cwd,
            env={**os.environ, **SAFE_ENV},
            capture_output=True,
            text=True,
            timeout=TOOL_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"git: {exc}") from exc


def _common_dir(cwd: Path, global_args: list[str]) -> Path:
    """The repository's shared git dir; reads no config that runs anything."""
    result = _run_git(
        cwd, [*global_args, "rev-parse", "--path-format=absolute", "--git-common-dir"]
    )
    if result.returncode != 0:
        raise ToolError(f"git rev-parse: {result.stderr.strip()}")
    return Path(result.stdout.strip()).resolve()


def _project_common_dir() -> Path:
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if not project:
        raise ToolError("CLAUDE_PROJECT_DIR is not set")
    return _common_dir(Path(project), [])


class GitCall:
    """One `git ... checkout|restore ...` found in the command line."""

    def __init__(self, cwd: Path, global_args: list[str], subcommand: str, args: list[str]):
        self.cwd = cwd
        self.global_args = global_args
        self.subcommand = subcommand
        self.args = args

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return _run_git(self.cwd, [*self.global_args, *args])

    def in_repo(self, common_dir: Path) -> bool:
        return _common_dir(self.cwd, self.global_args) == common_dir


def _tokens(command: str) -> list[str]:
    # A newline is punctuation, not whitespace: it separates commands (K303).
    lexer = shlex.shlex(command, posix=True, punctuation_chars=PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError as exc:
        raise ToolError(f"cannot parse the command: {exc}") from exc


def _segments(tokens: list[str]) -> list[list[str]]:
    segments: list[list[str]] = [[]]
    for token in tokens:
        if set(token) <= set(PUNCTUATION):
            segments.append([])
        else:
            segments[-1].append(token)
    return [segment for segment in segments if segment]


def _is_assignment(token: str) -> bool:
    return "=" in token and not token.startswith("-")


def _split_env(segment: list[str]) -> tuple[list[str], list[str]]:
    """(leading `NAME=value` assignments, the command), also through `env`/`export`."""
    index = 0
    while index < len(segment):
        if _is_assignment(segment[index]) or (index == 0 and segment[0] in ("env", "export")):
            index += 1
        else:
            break
    assignments = [token for token in segment[:index] if _is_assignment(token)]
    return assignments, segment[index:]


def _parse_git(segment: list[str]) -> tuple[list[str], str, list[str]] | None:
    """(global options, each with its value, subcommand, its arguments) of a git call."""
    if not segment or Path(segment[0]).name != "git":
        return None
    global_args: list[str] = []
    index = 1
    while index < len(segment) and segment[index].startswith("-"):
        takes_value = segment[index] in GIT_VALUE_OPTIONS and index + 1 < len(segment)
        global_args.append("=".join(segment[index : index + 2]) if takes_value else segment[index])
        index += 2 if takes_value else 1
    if index >= len(segment):
        return None
    return global_args, segment[index], segment[index + 1 :]


def _git_call(segment: list[str], cwd: Path) -> GitCall | None:
    parsed = _parse_git(segment)
    if parsed is None or parsed[1] not in ("checkout", "restore"):
        return None
    forwarded: list[str] = []
    for option in parsed[0]:
        name, _, value = option.partition("=")
        if name in FORWARDED_OPTIONS:
            forwarded += [name, value] if name in GIT_VALUE_OPTIONS else [option]
    return GitCall(cwd, forwarded, parsed[1], parsed[2])


def _sets_hooks_path(config: str) -> bool:
    """`config` is `<key>[=<value>]`, as passed to `git -c` or `--config-env`."""
    return config.partition("=")[0].strip().lower() == HOOKS_PATH


def _env_sets_hooks_path(assignment: str) -> bool:
    name, _, value = assignment.partition("=")
    if name.startswith("GIT_CONFIG_KEY_"):
        return _sets_hooks_path(value)
    return name == "GIT_CONFIG_PARAMETERS" and HOOKS_PATH in value.lower()


def _global_sets_hooks_path(global_args: list[str]) -> bool:
    for option in global_args:
        name, _, value = option.partition("=")
        if name in ("-c", "--config-env") and _sets_hooks_path(value):
            return True
    return False


def _config_sets_hooks_path(args: list[str]) -> bool:
    """`git config [set] core.hooksPath <value>`; reading or `--unset` is fine."""
    keys = [index for index, arg in enumerate(args) if arg.lower() == HOOKS_PATH]
    return any(not arg.startswith("-") for index in keys for arg in args[index + 1 :])


def _is_no_verify(option: str) -> bool:
    name = option.partition("=")[0]
    return len(name) >= NO_VERIFY_MIN_ABBREV and NO_VERIFY.startswith(name)


def _short_no_verify(cluster: str, value_letters: str) -> tuple[bool, bool]:
    """(has `n`, its last option takes the next argument) for one `-abc` cluster."""
    for position, letter in enumerate(cluster):
        if letter == "n":
            return True, False
        if letter in value_letters:
            return False, position == len(cluster) - 1
    return False, False


def _skips_verify(subcommand: str, args: list[str]) -> bool:
    if subcommand not in VERIFYING_SUBCOMMANDS:
        return False
    value_letters = SHORT_NO_VERIFY.get(subcommand)
    index = 0
    while index < len(args) and args[index] != "--":
        arg = args[index]
        index += 1
        if arg.startswith("--"):
            if _is_no_verify(arg):
                return True
        elif arg.startswith("-") and value_letters is not None:
            found, value_follows = _short_no_verify(arg[1:], value_letters)
            if found:
                return True
            index += 1 if value_follows else 0
    return False


def _pre_commit_skips(assignments: list[str]) -> set[str]:
    return {assignment.partition("=")[0] for assignment in assignments} & PRE_COMMIT_SKIP_VARS


def _pre_commit_refusal(raw: list[str], segment: list[str], skips: set[str]) -> str | None:
    """The refusal for a hook-running git call made with pre-commit's skips set."""
    parsed = _parse_git(segment)
    if not skips or parsed is None or parsed[1] not in VERIFYING_SUBCOMMANDS:
        return None
    names = ", ".join(sorted(skips))
    return (
        f"`{shlex.join(raw)}` runs with {names} set, which skips pre-commit hooks."
        f" Refused: {BYPASS_FIX}."
    )


def _skips_hooks(raw: list[str]) -> bool:
    assignments, segment = _split_env(raw)
    if any(_env_sets_hooks_path(assignment) for assignment in assignments):
        return True
    parsed = _parse_git(segment)
    if parsed is None:
        return False
    global_args, subcommand, args = parsed
    if subcommand == "config":
        return _config_sets_hooks_path(args)
    return _global_sets_hooks_path(global_args) or _skips_verify(subcommand, args)


def _split_args(args: list[str], value_options: set[str]) -> tuple[list[str], list[str], list[str]]:
    """(options, positionals before `--`, positionals after `--`)."""
    options: list[str] = []
    before: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--":
            return options, before, args[index + 1 :]
        if arg.startswith("-") and arg != "-":
            options.append(arg)
            if arg in value_options and index + 1 < len(args):
                index += 1
        else:
            before.append(arg)
        index += 1
    return options, before, []


def _is_commit(call: GitCall, name: str) -> bool:
    return call.git("rev-parse", "--verify", "--quiet", f"{name}^{{commit}}").returncode == 0


def _short_letters(options: list[str]) -> str:
    return "".join(opt[1:] for opt in options if not opt.startswith("--"))


def _checkout_paths(call: GitCall) -> list[str]:
    options, before, after = _split_args(call.args, CHECKOUT_VALUE_OPTIONS)
    if after:
        return after
    creating = bool(BRANCH_CREATING.intersection(options))
    # Without `--`, git reads the first word as a ref when it names a commit.
    if not creating and before and before[0] != "-" and not _is_commit(call, before[0]):
        return before
    paths = [] if creating else before[1:]
    if paths:
        return paths
    # A forced branch switch (or bare `checkout -f`) resets every tracked file.
    forced = "--force" in options or "f" in _short_letters(options)
    return [":/"] if forced else []


def _touches_worktree(options: list[str]) -> bool:
    letters = _short_letters(options)
    staged = "--staged" in options or "S" in letters
    worktree = "--worktree" in options or "W" in letters
    return worktree or not staged


def _restore_paths(call: GitCall) -> list[str]:
    options, before, after = _split_args(call.args, RESTORE_VALUE_OPTIONS)
    if not _touches_worktree(options):
        return []
    return before + after


def _dirty(call: GitCall, paths: list[str]) -> list[str]:
    result = call.git("status", "--porcelain", "--untracked-files=no", "--", *paths)
    if result.returncode != 0:
        raise ToolError(f"git status: {result.stderr.strip()}")
    return [line for line in result.stdout.splitlines() if line.strip()]


def _option_value(args: list[str], index: int, long: str, short: str) -> str | None:
    """The value of `--long X`, `--long=X`, `-s X` or `-sX` at `args[index]`."""
    arg = args[index]
    following = args[index + 1] if index + 1 < len(args) else None
    if arg in (long, short):
        return following
    if arg.startswith(long + "="):
        return arg[len(long) + 1 :]
    if arg.startswith(short) and not arg.startswith("--"):
        return arg[len(short) :].removeprefix("=")
    return None


def _gh_pr_body_file(segment: list[str]) -> tuple[str, str | None] | None:
    """(body file, `--head` branch or None) of `gh pr create|edit --body-file X`."""
    if len(segment) < 3 or Path(segment[0]).name != "gh" or segment[1] != "pr":
        return None
    if segment[2] not in GH_PR_BODY_SUBCOMMANDS:
        return None
    args = segment[3:]
    body_file: str | None = None
    head: str | None = None
    for index in range(len(args)):
        body_file = _option_value(args, index, "--body-file", "-F") or body_file
        head = _option_value(args, index, "--head", "-H") or head
    if body_file is None or body_file == "-":
        return None
    return body_file, head


def _current_branch(cwd: Path) -> str | None:
    # symbolic-ref only reads HEAD: no filter, fsmonitor or fetch, in any repo.
    result = _run_git(cwd, ["symbolic-ref", "--short", "--quiet", "HEAD"])
    return result.stdout.strip() if result.returncode == 0 else None


def _foreign_body_file(segment: list[str], cwd: Path) -> str | None:
    """The refusal for a PR body file without the branch's card key, if any."""
    parsed = _gh_pr_body_file(segment)
    if parsed is None:
        return None
    body_file, head = parsed
    branch = head or _current_branch(cwd)
    match = CARD_KEY.search(branch or "")
    if match is None:
        return None
    key = match.group(0).upper()
    if re.search(rf"(?<![a-z0-9]){key}(?![0-9])", body_file, re.IGNORECASE):
        return None
    return (
        f"`{shlex.join(segment)}` reads the PR body from `{body_file}`, which does not name"
        f" {key}, the card of branch `{branch}`. Parallel agents share the scratchpad, so a"
        f" generic body file can hold another PR's body. Refused: write the body to"
        f" `<scratchpad>/{key}/pr.md` and pass that file."
    )


def _direct_merge(segment: list[str]) -> str | None:
    """The refusal for `gh pr merge`, which skips the tested-tree check (K228)."""
    if segment[:1] and Path(segment[0]).name == "gh" and segment[1:3] == ["pr", "merge"]:
        return (
            f"`{shlex.join(segment)}` merges without checking that main gets the commit the"
            " full suite ran on (main may have moved since). Refused: run"
            " `uv run python scripts/merge_pr.py <pr> --tested <commit the suite ran on>`."
        )
    return None


def _cd(segment: list[str], cwd: Path) -> Path:
    if len(segment) < 2:
        return Path.home()
    target = Path(os.path.expanduser(segment[1]))
    return target if target.is_absolute() else cwd / target


def problems(command: str, cwd: Path) -> tuple[list[str], list[str]]:
    """(refusals, git calls skipped because they target a repo outside the project)."""
    found: list[str] = []
    skipped: list[str] = []
    project: Path | None = None
    # pre-commit skips set by an earlier `export SKIP=...` or `SKIP=...` in the line.
    line_skips: set[str] = set()
    for raw in _segments(_tokens(command)):
        if _skips_hooks(raw):
            found.append(f"`{shlex.join(raw)}` skips the git hooks. Refused: {BYPASS_FIX}.")
            continue
        assignments, segment = _split_env(raw)
        if not segment:
            line_skips |= _pre_commit_skips(assignments)
            continue
        skips = line_skips | _pre_commit_skips(assignments)
        refusal = (
            _pre_commit_refusal(raw, segment, skips)
            or _foreign_body_file(segment, cwd)
            or _direct_merge(segment)
        )
        if refusal:
            found.append(refusal)
            continue
        if segment[0] == "cd":
            cwd = _cd(segment, cwd)
            continue
        call = _git_call(segment, cwd)
        if call is None:
            continue
        project = project or _project_common_dir()
        if not call.in_repo(project):
            skipped.append(shlex.join(raw))
            continue
        paths = _checkout_paths(call) if call.subcommand == "checkout" else _restore_paths(call)
        if not paths:
            continue
        dirty = _dirty(call, paths)
        if dirty:
            found.append(
                f"`{shlex.join(raw)}` would discard uncommitted changes in: "
                + ", ".join(line[3:] for line in dirty)
                + f". Refused: {FIX}, then run it again."
            )
    return found, skipped


def main(stdin: str) -> str:
    try:
        payload = json.loads(stdin)
        if payload.get("tool_name") != "Bash":
            return ""
        command = payload.get("tool_input", {}).get("command") or ""
        found, skipped = problems(command, Path(payload.get("cwd") or os.getcwd()))
    # Fail open on anything unexpected: a bug here must never trap the agent.
    # The error is reported through systemMessage, not swallowed.
    except Exception as exc:
        return json.dumps({"systemMessage": f"git discard guard failed open: {exc!r}"})
    if not found and skipped:
        message = "git discard guard skipped (repository outside the project): "
        return json.dumps({"systemMessage": message + "; ".join(f"`{s}`" for s in skipped)})
    if not found:
        return ""
    reason = "\n".join(found)
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    )


if __name__ == "__main__":
    print(main(sys.stdin.read()), end="")
