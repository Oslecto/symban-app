import io
from uuid import UUID

import pytest
from PIL import Image

from apps.agents.domain.edits import AgentEdit, agent_changes, parse_agent_edit
from apps.agents.domain.entities import AgentColor
from apps.agents.domain.exceptions import (
    EmptyAgentEdit,
    InvalidAgentColor,
    InvalidAgentName,
    UnsupportedImageType,
)
from apps.agents.domain.images import AVATAR_SIZE

OLD_IMAGE = UUID("00000000-0000-4000-8000-000000000001")
NEW_IMAGE = UUID("00000000-0000-4000-8000-000000000002")


def _png(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (255, 0, 0)).save(buffer, "PNG")
    return buffer.getvalue()


@pytest.mark.unit
class TestParseAgentEdit:
    def test_validates_both_fields_like_create(self) -> None:
        assert parse_agent_edit("  Claude   coder ", " Blue ") == AgentEdit(
            name="Claude coder", color=AgentColor.BLUE
        )

    def test_a_field_left_out_stays_none(self) -> None:
        assert parse_agent_edit(None, "green") == AgentEdit(name=None, color=AgentColor.GREEN)
        assert parse_agent_edit("Coder", None) == AgentEdit(name="Coder", color=None)

    def test_rejects_an_edit_without_fields(self) -> None:
        with pytest.raises(EmptyAgentEdit, match=r"^Give a name, a color or an image\.$"):
            parse_agent_edit(None, None)

    def test_an_image_is_kept_as_the_processed_avatar(self) -> None:
        edit = parse_agent_edit(None, None, _png(300, 200))

        assert edit.image is not None
        assert Image.open(io.BytesIO(edit.image)).format == "WEBP"
        assert Image.open(io.BytesIO(edit.image)).size == (AVATAR_SIZE, AVATAR_SIZE)

    def test_an_empty_image_removes_it(self) -> None:
        assert parse_agent_edit(None, None, b"") == AgentEdit(name=None, color=None, image=b"")

    def test_rejects_a_file_that_is_not_an_accepted_image(self) -> None:
        with pytest.raises(UnsupportedImageType):
            parse_agent_edit("Coder", None, b"<svg onload='alert(1)'/>")

    def test_rejects_a_blank_name_with_the_create_message(self) -> None:
        with pytest.raises(InvalidAgentName, match=r"^Agent name is required\.$"):
            parse_agent_edit("  ", None)

    def test_rejects_a_color_outside_the_palette_with_the_create_message(self) -> None:
        with pytest.raises(InvalidAgentColor, match=r"^Pick one of the agent colors\.$"):
            parse_agent_edit(None, "#ff0000")


@pytest.mark.unit
class TestAgentChanges:
    def test_lists_each_changed_field_with_from_and_to(self) -> None:
        edit = AgentEdit(name="Coder 2", color=AgentColor.BLUE)

        assert agent_changes(edit, name="Coder", color="orange") == {
            "name": {"from": "Coder", "to": "Coder 2"},
            "color": {"from": "orange", "to": "blue"},
        }

    def test_leaves_out_fields_that_do_not_change(self) -> None:
        edit = AgentEdit(name="Coder", color=AgentColor.BLUE)

        assert agent_changes(edit, name="Coder", color="orange") == {
            "color": {"from": "orange", "to": "blue"}
        }

    def test_leaves_out_fields_the_edit_does_not_name(self) -> None:
        edit = AgentEdit(name=None, color=AgentColor.ORANGE)

        assert agent_changes(edit, name="Coder", color="orange") == {}

    def test_a_change_of_case_is_a_change(self) -> None:
        edit = AgentEdit(name="CODER", color=None)

        assert agent_changes(edit, name="Coder", color="orange") == {
            "name": {"from": "Coder", "to": "CODER"}
        }

    def test_a_new_image_is_a_change_from_the_old_id_to_the_new_one(self) -> None:
        edit = AgentEdit(name=None, color=None, image=b"webp")

        assert agent_changes(
            edit, name="Coder", color="orange", image_id=OLD_IMAGE, new_image_id=NEW_IMAGE
        ) == {"image": {"from": str(OLD_IMAGE), "to": str(NEW_IMAGE)}}

    def test_a_first_image_changes_from_none(self) -> None:
        edit = AgentEdit(name=None, color=None, image=b"webp")

        assert agent_changes(
            edit, name="Coder", color="orange", image_id=None, new_image_id=NEW_IMAGE
        ) == {"image": {"from": "", "to": str(NEW_IMAGE)}}

    def test_removing_an_image_changes_it_to_none(self) -> None:
        edit = AgentEdit(name=None, color=None, image=b"")

        assert agent_changes(edit, name="Coder", color="orange", image_id=OLD_IMAGE) == {
            "image": {"from": str(OLD_IMAGE), "to": ""}
        }

    def test_removing_no_image_changes_nothing(self) -> None:
        edit = AgentEdit(name=None, color=None, image=b"")

        assert agent_changes(edit, name="Coder", color="orange", image_id=None) == {}
