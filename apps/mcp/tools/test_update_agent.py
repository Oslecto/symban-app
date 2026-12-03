import base64
import io
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from django.conf import settings
from django.test import override_settings
from PIL import Image

from apps.agents.factories import AgentFactory
from apps.agents.usecases import get_agent
from apps.boards.factories import BoardFactory
from apps.mcp._mcp_helpers import workspace_session
from apps.mcp.schema import validate_arguments
from apps.mcp.tools import list_agents
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.update_agent import TOOL

if TYPE_CHECKING:
    from apps.agents.models import Agent as AgentRow


@pytest.fixture
def ceo(db: None) -> "AgentRow":
    return AgentFactory.create(name="Kanban CEO", color="indigo")


def _stored(agent_id: int) -> tuple[str, str]:
    row = get_agent.execute(agent_id)
    return row.name, row.color


def _png_base64() -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (300, 200), (0, 0, 255)).save(buffer, "PNG")
    return base64.b64encode(buffer.getvalue()).decode()


def _avatar_files(folder: Path) -> list[str]:
    avatars = folder / "avatars"
    return sorted(path.name for path in avatars.iterdir()) if avatars.exists() else []


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateAgentImage:
    """K219.2: `image` (base64, "" removes) on the same tool and use case."""

    def test_sets_the_image_and_answers_its_url(
        self, ceo: "AgentRow", attachments_storage: Path
    ) -> None:
        result = TOOL.handler(ceo, {"agent_id": ceo.pk, "image": _png_base64(), "event_id": "e1"})

        image_id = get_agent.execute(ceo.pk).image_id
        assert image_id is not None
        assert result["changed"] == ["image"]
        assert result["agent"]["image_url"] == f"/avatars/{image_id}.webp"
        assert _avatar_files(attachments_storage) == [f"{image_id}.webp"]

    def test_list_agents_shows_the_image_url(self, ceo: "AgentRow") -> None:
        TOOL.handler(ceo, {"agent_id": ceo.pk, "image": _png_base64(), "event_id": "e1"})

        listed = list_agents.TOOL.handler(workspace_session(ceo.workspace_id), {})

        image_id = get_agent.execute(ceo.pk).image_id
        assert [a["image_url"] for a in listed["agents"]] == [f"/avatars/{image_id}.webp"]

    def test_an_empty_image_removes_it(
        self,
        ceo: "AgentRow",
        attachments_storage: Path,
        django_capture_on_commit_callbacks: Any,
    ) -> None:
        TOOL.handler(ceo, {"agent_id": ceo.pk, "image": _png_base64(), "event_id": "e1"})

        with django_capture_on_commit_callbacks(execute=True):
            result = TOOL.handler(ceo, {"agent_id": ceo.pk, "image": "", "event_id": "e2"})

        assert (result["changed"], result["agent"]["image_url"]) == (["image"], None)
        assert get_agent.execute(ceo.pk).image_id is None
        assert _avatar_files(attachments_storage) == []

    def test_replay_with_an_image_stores_one_file(
        self, ceo: "AgentRow", attachments_storage: Path
    ) -> None:
        arguments = {"agent_id": ceo.pk, "image": _png_base64(), "event_id": "e1"}
        first = TOOL.handler(ceo, arguments)

        again = TOOL.handler(ceo, arguments)

        assert again == first
        assert len(_avatar_files(attachments_storage)) == 1
        assert get_agent.execute(ceo.pk).revision == 1

    @pytest.mark.parametrize(
        ("image", "message"),
        [
            ("not base64!", "image is not valid base64."),
            (base64.b64encode(b"<svg onload='x'/>").decode(), "Use a PNG, JPEG or WebP image."),
        ],
    )
    def test_a_bad_image_is_a_tool_error_that_changes_nothing(
        self, ceo: "AgentRow", attachments_storage: Path, image: str, message: str
    ) -> None:
        with pytest.raises(ToolError) as error:
            TOOL.handler(ceo, {"agent_id": ceo.pk, "image": image, "event_id": "e1"})

        # A ToolError is the non-transient answer: do not retry as is.
        assert str(error.value) == message
        assert get_agent.execute(ceo.pk).image_id is None
        assert _avatar_files(attachments_storage) == []

    def test_an_oversized_text_is_refused_before_decoding(self, ceo: "AgentRow") -> None:
        with pytest.raises(ToolError, match=r"^This image is 2\.1 MB\. The limit is 2 MB\.$"):
            TOOL.handler(ceo, {"agent_id": ceo.pk, "image": "A" * 2_900_000, "event_id": "e1"})

    def test_without_storage_it_says_images_are_not_configured(self, ceo: "AgentRow") -> None:
        storages = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=storages), pytest.raises(ToolError) as error:
            TOOL.handler(ceo, {"agent_id": ceo.pk, "image": "", "event_id": "e1"})

        assert str(error.value) == "Images are not configured on this server."


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateAgent:
    def test_an_agent_edits_a_peer_of_its_board(self, ceo: "AgentRow") -> None:
        coder = AgentFactory.create(workspace_id=ceo.workspace_id, name="Coder")

        result = TOOL.handler(
            ceo, {"agent_id": coder.pk, "name": " Coder  2 ", "color": "pink", "event_id": "e1"}
        )

        assert result == {
            "agent": {
                "id": coder.pk,
                "name": "Coder 2",
                "color": "pink",
                "board": {"id": coder.board_id, "name": coder.board.name},
                "archived_at": None,
                "image_url": None,
            },
            "changed": ["name", "color"],
        }
        assert _stored(coder.pk) == ("Coder 2", "pink")

    def test_an_agent_edits_itself(self, ceo: "AgentRow") -> None:
        result = TOOL.handler(ceo, {"agent_id": ceo.pk, "color": "olive", "event_id": "e1"})

        assert result["changed"] == ["color"]
        assert _stored(ceo.pk) == ("Kanban CEO", "olive")

    def test_replay_with_the_same_event_id_answers_the_first_result(self, ceo: "AgentRow") -> None:
        first = TOOL.handler(ceo, {"agent_id": ceo.pk, "name": "CEO", "event_id": "e1"})

        again = TOOL.handler(ceo, {"agent_id": ceo.pk, "name": "Boss", "event_id": "e1"})

        assert again == first
        assert _stored(ceo.pk) == ("CEO", "indigo")

    def test_idempotent_same_values_answer_nothing_changed(self, ceo: "AgentRow") -> None:
        result = TOOL.handler(ceo, {"agent_id": ceo.pk, "name": "Kanban CEO", "event_id": "e1"})

        assert result["changed"] == []
        assert get_agent.execute(ceo.pk).revision == 0

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"name": " "}, "Agent name is required."),
            ({"name": "x" * 41}, "Agent name must be at most 40 characters."),
            ({"color": "red"}, "Pick one of the agent colors."),
            ({}, "Give a name, a color or an image."),
        ],
    )
    def test_invalid_input_is_a_tool_error_with_the_create_message(
        self, ceo: "AgentRow", arguments: dict[str, str], message: str
    ) -> None:
        with pytest.raises(ToolError) as error:
            TOOL.handler(ceo, {"agent_id": ceo.pk, "event_id": "e1", **arguments})

        assert str(error.value) == message
        assert _stored(ceo.pk) == ("Kanban CEO", "indigo")

    def test_a_color_outside_the_palette_reaches_the_use_case_message(
        self, ceo: "AgentRow"
    ) -> None:
        # The schema lets it through, so the agent reads the same words as
        # the agents page, not a schema error.
        arguments = {"agent_id": ceo.pk, "color": "red", "event_id": "e1", "as_agent": ceo.pk}
        validate_arguments(TOOL.input_schema, arguments)

        with pytest.raises(ToolError, match=r"^Pick one of the agent colors\.$"):
            TOOL.handler(ceo, {"agent_id": ceo.pk, "color": "red", "event_id": "e1"})

    def test_a_name_taken_on_the_board_is_a_tool_error(self, ceo: "AgentRow") -> None:
        AgentFactory.create(workspace_id=ceo.workspace_id, name="Coder")

        with pytest.raises(ToolError) as error:
            TOOL.handler(ceo, {"agent_id": ceo.pk, "name": "coder", "event_id": "e1"})

        assert str(error.value) == "An agent with this name already exists on this board."

    def test_an_agent_of_another_board_is_refused(self, ceo: "AgentRow") -> None:
        board = BoardFactory.create(workspace_id=ceo.workspace_id, name="Ops")
        other = AgentFactory.create(board=board, name="Ops bot")

        with pytest.raises(ToolError, match=r"^as_agent \d+ belongs to board"):
            TOOL.handler(ceo, {"agent_id": other.pk, "name": "Mine", "event_id": "e1"})

        assert _stored(other.pk) == ("Ops bot", "orange")

    def test_an_agent_of_another_workspace_reads_as_unknown(self, ceo: "AgentRow") -> None:
        foreign = AgentFactory.create()

        with pytest.raises(ToolError) as error:
            TOOL.handler(ceo, {"agent_id": foreign.pk, "name": "Mine", "event_id": "e1"})

        assert str(error.value) == (
            f"agent_id {foreign.pk} is not an agent of your workspace (list_agents)."
        )
