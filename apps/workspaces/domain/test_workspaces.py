import pytest

from apps.workspaces.domain.workspaces import MAX_WORKSPACE_NAME_LENGTH, personal_workspace_name


@pytest.mark.unit
class TestPersonalWorkspaceName:
    def test_names_it_after_the_person(self) -> None:
        assert personal_workspace_name("Ana Example") == "Ana Example's workspace"

    def test_keeps_a_name_at_the_limit(self) -> None:
        name = "x" * (MAX_WORKSPACE_NAME_LENGTH - len("'s workspace"))

        assert personal_workspace_name(name) == name + "'s workspace"

    def test_shortens_a_long_display_name_to_fit(self) -> None:
        # first_name and last_name hold 150 characters each; the column holds 80.
        name = personal_workspace_name("A" * 300)

        assert len(name) == MAX_WORKSPACE_NAME_LENGTH
        assert name.endswith("…'s workspace")
