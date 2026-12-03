import re
from typing import ClassVar

import pytest
from django.core.cache import caches
from django.test import Client

from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard
from apps.agents.factories import AgentFactory
from apps.boards import usecases
from apps.boards.domain.card_fields import FieldInput
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, get_board, list_board_fields, set_board_fields
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools import get_board_version, update_board
from apps.mcp.tools.base import JSONObject, ToolError
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateBoard:
    def test_renames_a_board_of_the_agents_workspace(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        result = update_board.TOOL.handler(
            AgentFactory.create(board=board),
            {"board_id": board.id, "name": "Inside sales", "event_id": "e-1"},
        )

        assert result == {
            "board": {"id": board.id, "name": "Inside sales", "archived": False},
            "changed": True,
        }
        assert get_board.execute(workspace_id, board.id).name == "Inside sales"

    def test_replay_returns_the_first_result_and_changes_nothing(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)
        arguments = {"board_id": board.id, "name": "Inside sales", "event_id": "e-1"}
        first = update_board.TOOL.handler(agent, arguments)
        usecases.update_board.execute(workspace_id, board.id, "Sales")

        replayed = update_board.TOOL.handler(agent, arguments)

        assert replayed == first
        assert first["board"] == {"id": board.id, "name": "Inside sales", "archived": False}
        assert get_board.execute(workspace_id, board.id).name == "Sales"

    def test_without_a_change_is_a_tool_error(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        with pytest.raises(
            ToolError, match="Give a new name, archived, fields or rotate_watch_url"
        ):
            update_board.TOOL.handler(
                AgentFactory.create(board=board), {"board_id": board.id, "event_id": "e-1"}
            )

    @pytest.mark.parametrize(
        ("name", "error"),
        [
            ("dev", "A board with this name already exists in this workspace."),
            ("  ", "Board name is required."),
        ],
    )
    def test_a_taken_or_blank_name_is_a_tool_error(self, name: str, error: str) -> None:
        workspace_id = WorkspaceFactory.create().id
        create_board.execute(workspace_id, BoardData(name="Dev"))
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        with pytest.raises(ToolError, match=error):
            update_board.TOOL.handler(
                AgentFactory.create(board=board),
                {"board_id": board.id, "name": name, "event_id": "e-1"},
            )

        assert get_board.execute(workspace_id, board.id).name == "Sales"

    def test_an_agent_of_another_board_is_refused(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        other = create_board.execute(workspace_id, BoardData(name="Dev"))

        with pytest.raises(ToolError, match="where this write acts") as raised:
            update_board.TOOL.handler(
                AgentFactory.create(board=other),
                {"board_id": board.id, "name": "Mine", "event_id": "e-1"},
            )

        assert isinstance(raised.value.__cause__, ActingAgentOnAnotherBoard)
        assert get_board.execute(workspace_id, board.id).name == "Sales"

    def test_a_board_of_another_workspace_is_a_tool_error(self) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))

        with pytest.raises(ToolError, match=f"Board {theirs.id} not found"):
            update_board.TOOL.handler(
                FakeAgent(workspace_id=WorkspaceFactory.create().id),
                {"board_id": theirs.id, "name": "Mine", "event_id": "e-1"},
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateBoardArchived:
    """K157.5: archived on update_board, with the effect of the UI's Archive."""

    def _boards(self) -> tuple[int, int, int]:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        other = create_board.execute(workspace_id, BoardData(name="Dev"))
        return workspace_id, board.id, other.id

    def test_an_agent_of_the_board_archives_and_unarchives_it(self) -> None:
        workspace_id, board_id, _ = self._boards()
        agent = AgentFactory.create(board_id=board_id)

        archived = update_board.TOOL.handler(
            agent, {"board_id": board_id, "archived": True, "event_id": "e-1"}
        )
        restored = update_board.TOOL.handler(
            agent, {"board_id": board_id, "archived": False, "event_id": "e-2"}
        )

        assert archived == {
            "board": {"id": board_id, "name": "Sales", "archived": True},
            "changed": True,
        }
        assert restored["board"]["archived"] is False
        assert get_board.execute(workspace_id, board_id).archived_at is None

    def test_asking_for_the_state_it_has_is_changed_false(self) -> None:
        _, board_id, _ = self._boards()

        result = update_board.TOOL.handler(
            AgentFactory.create(board_id=board_id),
            {"board_id": board_id, "archived": False, "event_id": "e-1"},
        )

        assert result["changed"] is False

    def test_replay_returns_the_first_result_and_archives_once(self) -> None:
        workspace_id, board_id, _ = self._boards()
        agent = AgentFactory.create(board_id=board_id)
        arguments = {"board_id": board_id, "archived": True, "event_id": "e-1"}
        first = update_board.TOOL.handler(agent, arguments)
        stamped = get_board.execute(workspace_id, board_id).archived_at

        replayed = update_board.TOOL.handler(agent, arguments)

        assert replayed == first
        assert get_board.execute(workspace_id, board_id).archived_at == stamped

    def test_an_agent_of_another_board_is_refused(self) -> None:
        workspace_id, board_id, other_id = self._boards()

        with pytest.raises(ToolError, match="where this write acts"):
            update_board.TOOL.handler(
                AgentFactory.create(board_id=other_id),
                {"board_id": board_id, "archived": True, "event_id": "e-1"},
            )

        assert get_board.execute(workspace_id, board_id).archived_at is None

    def test_the_last_active_board_is_a_tool_error(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Only"))

        with pytest.raises(ToolError, match="A workspace keeps at least one active board"):
            update_board.TOOL.handler(
                AgentFactory.create(board=board),
                {"board_id": board.id, "archived": True, "event_id": "e-1"},
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateBoardFields:
    """K257: fields=[...] is the board's whole card-field list."""

    FIELDS: ClassVar[list[JSONObject]] = [
        {"name": "Deadline", "type": "date", "on_card": True},
        {"key": "risk_level", "name": "Risk", "type": "select", "options": ["Low", "High"]},
    ]
    ANSWER: ClassVar[list[JSONObject]] = [
        {"key": "deadline", "name": "Deadline", "type": "date", "on_card": True},
        {"key": "risk_level", "name": "Risk", "type": "select", "options": ["Low", "High"]},
    ]
    MR_LINK: ClassVar[JSONObject] = {"name": "MR", "type": "url"}

    def test_sets_the_fields_and_answers_them(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        result = update_board.TOOL.handler(
            AgentFactory.create(board=board),
            {"board_id": board.id, "fields": self.FIELDS, "event_id": "e-1"},
        )

        assert result == {
            "board": {"id": board.id, "name": "Sales", "archived": False},
            "changed": True,
            "fields": self.ANSWER,
        }
        assert [f.key for f in list_board_fields.execute(workspace_id, board.id)] == [
            "deadline",
            "risk_level",
        ]

    def test_idempotent_the_same_list_with_a_new_event_is_changed_false(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)
        update_board.TOOL.handler(
            agent, {"board_id": board.id, "fields": self.FIELDS, "event_id": "e-1"}
        )

        again = update_board.TOOL.handler(
            agent, {"board_id": board.id, "fields": self.FIELDS, "event_id": "e-2"}
        )

        assert (again["changed"], again["fields"]) == (False, self.ANSWER)

    def test_replay_returns_the_first_result_and_changes_nothing(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)
        arguments = {"board_id": board.id, "fields": self.FIELDS, "event_id": "e-1"}
        first = update_board.TOOL.handler(agent, arguments)
        set_board_fields.execute(workspace_id, board.id, [])

        replayed = update_board.TOOL.handler(agent, arguments)

        assert replayed == first
        assert list_board_fields.execute(workspace_id, board.id) == ()

    @pytest.mark.parametrize(
        ("fields", "error"),
        [
            ([{"name": "Risk", "type": "select"}], "Give the field “Risk” 1 to 20 options."),
            (
                [{"name": "Notes", "type": "long_text", "on_card": True}],
                "A long text field never shows on the card.",
            ),
        ],
    )
    def test_an_invalid_list_is_a_tool_error(self, fields: list[JSONObject], error: str) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        with pytest.raises(ToolError, match=re.escape(error)):
            update_board.TOOL.handler(
                AgentFactory.create(board=board),
                {"board_id": board.id, "fields": fields, "event_id": "e-1"},
            )

        assert list_board_fields.execute(workspace_id, board.id) == ()

    def test_a_removed_field_as_another_type_asks_for_drop_old_values(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        set_board_fields.execute(workspace_id, board.id, [FieldInput(name="MR", type="text")])
        set_board_fields.execute(workspace_id, board.id, [])

        error = "“MR” was a text field; its old values will be dropped. "
        error += "Send drop_old_values: true to add it anyway."
        with pytest.raises(ToolError, match=f"^{re.escape(error)}$"):
            update_board.TOOL.handler(
                AgentFactory.create(board=board),
                {"board_id": board.id, "fields": [self.MR_LINK], "event_id": "e-1"},
            )

        assert list_board_fields.execute(workspace_id, board.id) == ()

    def test_drop_old_values_brings_a_removed_field_back_as_another_type(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        set_board_fields.execute(workspace_id, board.id, [FieldInput(name="MR", type="text")])
        set_board_fields.execute(workspace_id, board.id, [])

        result = update_board.TOOL.handler(
            AgentFactory.create(board=board),
            {
                "board_id": board.id,
                "fields": [self.MR_LINK],
                "drop_old_values": True,
                "event_id": "e-1",
            },
        )

        assert (result["changed"], result["fields"]) == (
            True,
            [{"key": "mr", "name": "MR", "type": "url"}],
        )

    def test_replay_of_drop_old_values_returns_the_first_result_and_changes_nothing(
        self,
    ) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        set_board_fields.execute(workspace_id, board.id, [FieldInput(name="MR", type="text")])
        set_board_fields.execute(workspace_id, board.id, [])
        agent = AgentFactory.create(board=board)
        arguments = {
            "board_id": board.id,
            "fields": [self.MR_LINK],
            "drop_old_values": True,
            "event_id": "e-1",
        }
        first = update_board.TOOL.handler(agent, arguments)
        set_board_fields.execute(workspace_id, board.id, [])

        replayed = update_board.TOOL.handler(agent, arguments)

        assert replayed == first
        assert list_board_fields.execute(workspace_id, board.id) == ()

    def test_the_schema_bounds_the_list_and_names_the_types(self) -> None:
        schema = update_board.TOOL.input_schema["properties"]["fields"]

        assert schema["maxItems"] == 20
        assert schema["items"]["properties"]["type"]["enum"] == [
            "text",
            "long_text",
            "url",
            "date",
            "number",
            "select",
        ]


@pytest.mark.integration
@pytest.mark.django_db
class TestRotateWatchUrl:
    """K284.2: rotate_watch_url gives the board a new public version URL;
    the old one answers 404 and get_board_version returns the new one."""

    def test_the_old_url_is_gone_and_get_board_version_has_the_new_one(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)
        caches["ratelimit"].clear()
        old = get_board_version.TOOL.handler(agent, {"board_id": board.id})["watch_url"]

        result = update_board.TOOL.handler(
            agent, {"board_id": board.id, "rotate_watch_url": True, "event_id": "e-rotate"}
        )

        new = get_board_version.TOOL.handler(agent, {"board_id": board.id})["watch_url"]
        assert result == {
            "board": {"id": board.id, "name": "Sales", "archived": False},
            "changed": True,
        }
        assert new != old
        assert Client().get(_path(old)).status_code == 404
        assert Client().get(_path(new)).status_code == 200

    def test_replay_rotates_once(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)
        arguments = {"board_id": board.id, "rotate_watch_url": True, "event_id": "e-rotate"}
        first = update_board.TOOL.handler(agent, arguments)
        after_first = get_board_version.TOOL.handler(agent, {"board_id": board.id})["watch_url"]

        replayed = update_board.TOOL.handler(agent, arguments)

        assert replayed == first
        assert (
            get_board_version.TOOL.handler(agent, {"board_id": board.id})["watch_url"]
            == after_first
        )

    def test_an_agent_of_another_board_is_refused(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        other = create_board.execute(workspace_id, BoardData(name="Dev"))
        key = usecases.get_watch_key.execute(workspace_id, board.id)

        with pytest.raises(ToolError, match="board"):
            update_board.TOOL.handler(
                AgentFactory.create(board=other),
                {"board_id": board.id, "rotate_watch_url": True, "event_id": "e-1"},
            )

        assert usecases.get_watch_key.execute(workspace_id, board.id) == key


def _path(url: str) -> str:
    return url[url.index("/b/") :]
