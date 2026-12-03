import pytest

from core.user_action import UserAction, user_action, user_action_of


@pytest.mark.unit
class TestUserAction:
    def test_records_the_mcp_tools_that_cover_the_use_case(self) -> None:
        @user_action("approve", "reply")
        def execute() -> str:
            return "answered"

        assert user_action_of(execute) == UserAction(mcp_tools=("approve", "reply"), ui_only=False)

    def test_returns_the_use_case_unchanged(self) -> None:
        def execute(x: int) -> int:
            return x + 1

        assert user_action("get_task")(execute) is execute
        assert execute(1) == 2

    def test_records_a_ui_only_exemption(self) -> None:
        @user_action(ui_only=True)
        def execute() -> None:
            return None

        assert user_action_of(execute) == UserAction(mcp_tools=(), ui_only=True)

    def test_a_ui_only_use_case_names_no_tool(self) -> None:
        with pytest.raises(ValueError, match="UI-only use case cannot name an MCP tool"):
            user_action("create_agent", ui_only=True)

    def test_an_unmarked_function_has_no_user_action(self) -> None:
        def execute() -> None:
            return None

        assert user_action_of(execute) is None
