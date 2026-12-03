"""Tests for the pre-commit check against personal author emails (K447)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_author as hook

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).with_name("check_author.py")

# A fictional work domain: the real one lives only in the machine's git config.
WORK = "example-corp.test"


@pytest.mark.parametrize(
    ("email", "suffix"),
    [
        pytest.param(f"someone@{WORK}", f"@{WORK}", id="configured-domain"),
        pytest.param(f"Someone@{WORK.upper()}", f"@{WORK}", id="any-case"),
        pytest.param("me@MacBook-Pro.local", ".local", id="made-up-by-git"),
    ],
)
def test_refuses_personal_emails(email: str, suffix: str) -> None:
    assert hook.refusal(email, (WORK,)) == (
        f"author email {email!r} ends in {suffix!r}: it would go public with the commit."
    )


@pytest.mark.parametrize(
    "email",
    [
        pytest.param("159542310+Oslecto@users.noreply.github.com", id="github-noreply"),
        pytest.param(f"dev@{WORK}.br", id="other-domain"),
        pytest.param(f"dev@sub{WORK}", id="domain-is-a-suffix-of-another"),
        pytest.param("someone@localhost", id="not-dot-local"),
    ],
)
def test_allows_public_emails(email: str) -> None:
    assert hook.refusal(email, (WORK,)) is None


def test_without_configured_domains_only_dot_local_is_refused() -> None:
    assert hook.refusal(f"someone@{WORK}", ()) is None
    assert hook.refusal("me@host.local", ()) == (
        "author email 'me@host.local' ends in '.local': it would go public with the commit."
    )


def test_reads_the_email_out_of_git_ident() -> None:
    ident = "Dev <dev@example.com> 1733241600 -0300\n"
    assert hook.author_email(ident) == "dev@example.com"


def _run(email: str, *args: str, refuse: tuple[str, ...] = ()) -> subprocess.CompletedProcess[str]:
    # GIT_CONFIG_COUNT injects config into this process only: the machine's
    # git config is never written.
    env = {**os.environ, "GIT_AUTHOR_NAME": "Dev", "GIT_AUTHOR_EMAIL": email}
    env["GIT_CONFIG_COUNT"] = str(len(refuse))
    for index, domain in enumerate(refuse):
        env[f"GIT_CONFIG_KEY_{index}"] = hook.CONFIG_KEY
        env[f"GIT_CONFIG_VALUE_{index}"] = domain
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env
    )


def test_strict_refuses_the_commit_and_says_how_to_fix() -> None:
    result = _run("me@MacBook-Pro.local", "--strict")
    assert result.returncode == 1
    assert result.stderr.startswith("error: author email 'me@MacBook-Pro.local' ends in '.local'")
    assert "git config user.email" in result.stderr


def test_reads_the_refused_domains_from_git_config() -> None:
    email = f"someone@{WORK}"
    result = _run(email, "--strict", refuse=("other.test", WORK))
    assert result.returncode == 1
    assert result.stderr.startswith(f"error: author email '{email}' ends in '@{WORK}'")


def test_default_only_warns() -> None:
    email = f"someone@{WORK}"
    result = _run(email, refuse=(WORK,))
    assert result.returncode == 0
    assert result.stderr.startswith(f"warning: author email '{email}'")


def test_public_email_passes_silently_even_when_strict() -> None:
    result = _run("159542310+Oslecto@users.noreply.github.com", "--strict", refuse=(WORK,))
    assert (result.returncode, result.stderr) == (0, "")


def test_a_git_config_error_fails_instead_of_passing() -> None:
    # K451: a broken config used to read as "no refused domains".
    env = {**os.environ, "GIT_AUTHOR_NAME": "Dev", "GIT_AUTHOR_EMAIL": f"someone@{WORK}"}
    env["GIT_CONFIG_COUNT"] = "1"  # no GIT_CONFIG_KEY_0: git exits 128
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--strict"], capture_output=True, text=True, env=env
    )
    assert result.returncode == 2
    assert result.stderr.startswith(f"error: could not read {hook.CONFIG_KEY} from git config:")
