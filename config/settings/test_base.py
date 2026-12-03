from pathlib import Path

import pytest
from django.contrib.staticfiles import finders

from config.settings.base import find_env_file


@pytest.mark.unit
def test_uses_the_env_file_next_to_the_project(tmp_path: Path) -> None:
    (tmp_path / ".env").touch()

    assert find_env_file(tmp_path) == tmp_path / ".env"


@pytest.mark.unit
def test_worktree_inherits_the_main_checkout_env_file(tmp_path: Path) -> None:
    (tmp_path / ".env").touch()
    worktree = tmp_path / ".claude" / "worktrees" / "feature-x"
    worktree.mkdir(parents=True)

    assert find_env_file(worktree) == tmp_path / ".env"


@pytest.mark.unit
def test_does_not_read_an_env_file_above_the_checkout(tmp_path: Path) -> None:
    # A stray ~/.env (or one in a parent folder holding several projects)
    # must not silently configure this project.
    (tmp_path / ".env").touch()
    checkout = tmp_path / "kanban-ia"
    checkout.mkdir()

    assert find_env_file(checkout) is None


@pytest.mark.unit
def test_worktree_does_not_read_an_env_file_above_the_main_checkout(tmp_path: Path) -> None:
    (tmp_path / ".env").touch()
    worktree = tmp_path / "kanban-ia" / ".claude" / "worktrees" / "feature-x"
    worktree.mkdir(parents=True)

    assert find_env_file(worktree) is None


@pytest.mark.integration
def test_collectstatic_finds_core_static_files_once() -> None:
    # core is an installed app, so AppDirectoriesFinder already picks up
    # core/static; listing it in STATICFILES_DIRS too made collectstatic copy
    # every file twice (and the later copy silently wins).
    assert finders.find("css/app.css", find_all=True) == [
        str(Path(__file__).resolve().parents[2] / "core" / "static" / "css" / "app.css")
    ]
