"""Tests for the pre-commit check against personal terms in committed files (K451)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_content as hook

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).with_name("check_content.py")

# Fictional terms: the real ones live only in the machine's git config.
DOMAIN = "example-corp.test"
NAME = "Fulano"


def _env(refuse: tuple[str, ...]) -> dict[str, str]:
    # GIT_CONFIG_COUNT injects config into this process only, and the global
    # and system files are left out: the machine's real terms never take part.
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    env["GIT_CONFIG_COUNT"] = str(len(refuse))
    for index, term in enumerate(refuse):
        env[f"GIT_CONFIG_KEY_{index}"] = hook.CONFIG_KEY
        env[f"GIT_CONFIG_VALUE_{index}"] = term
    return env


def _run(
    tmp_path: Path,
    files: dict[str, str],
    refuse: tuple[str, ...],
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    # cwd is not a repository: no local git config either.
    return subprocess.run(
        [sys.executable, str(SCRIPT), *files],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=env or _env(refuse),
    )


def test_refuses_the_original_mistake(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        {"scripts/check_author.py": f'"""Doc."""\n\nWORK_DOMAIN = "{DOMAIN}"\n'},
        refuse=(DOMAIN,),
    )
    assert result.returncode == 1
    assert result.stderr.startswith(
        f"error: scripts/check_author.py:3 contains {DOMAIN!r}, "
        "a term the local git config refuses (content-check.refuse)"
    )


def test_compares_without_case_and_names_only_the_term_found(tmp_path: Path) -> None:
    result = _run(tmp_path, {"README.md": f"by {NAME.upper()}\n"}, refuse=(DOMAIN, NAME))
    assert result.returncode == 1
    assert f"README.md:1 contains {NAME!r}" in result.stderr
    assert DOMAIN not in result.stderr


def test_reports_every_file_and_term(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        {"a.py": f"x = '{DOMAIN}'\n", "b.md": "ok\n", "c.txt": f"\n\n{NAME}\n"},
        refuse=(DOMAIN, NAME),
    )
    assert result.returncode == 1
    errors = [line for line in result.stderr.splitlines() if line.startswith("error:")]
    assert [error.split(" contains ")[0] for error in errors] == ["error: a.py:1", "error: c.txt:3"]


def test_clean_files_pass_silently(tmp_path: Path) -> None:
    result = _run(tmp_path, {"a.py": "x = 'example.test'\n"}, refuse=(DOMAIN, NAME))
    assert (result.returncode, result.stderr) == (0, "")


def test_without_configured_terms_everything_passes(tmp_path: Path) -> None:
    result = _run(tmp_path, {"a.py": f"x = '{DOMAIN}'\n"}, refuse=())
    assert (result.returncode, result.stderr) == (0, "")


@pytest.mark.parametrize("path", sorted(hook.EXEMPT))
def test_already_committed_migrations_are_exempt(tmp_path: Path, path: str) -> None:
    result = _run(tmp_path, {path: f"# {NAME}\n"}, refuse=(NAME,))
    assert (result.returncode, result.stderr) == (0, "")


def test_exemption_is_by_exact_path(tmp_path: Path) -> None:
    other = "apps/tasks/migrations/0099_new.py"
    result = _run(tmp_path, {other: f"# {NAME}\n"}, refuse=(NAME,))
    assert result.returncode == 1
    assert f"{other}:1 contains {NAME!r}" in result.stderr


def test_a_git_config_error_fails_instead_of_passing(tmp_path: Path) -> None:
    env = _env((DOMAIN,))
    del env["GIT_CONFIG_KEY_0"]  # a broken config: git exits 128
    result = _run(tmp_path, {"a.py": f"x = '{DOMAIN}'\n"}, refuse=(), env=env)
    assert result.returncode == 2
    assert result.stderr.startswith(f"error: could not read {hook.CONFIG_KEY} from git config:")
