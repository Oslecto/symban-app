import pytest

from apps.boards.domain.live import group_name


@pytest.mark.unit
def test_each_workspace_has_its_own_group() -> None:
    assert (group_name(3), group_name(30)) == ("ws3", "ws30")
