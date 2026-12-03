import io
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest
from django.conf import settings
from django.test import override_settings
from PIL import Image

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import (
    ActingAgentOnAnotherBoard,
    AgentArchived,
    AgentNameAlreadyTaken,
    AgentNotFound,
    AvatarsNotConfigured,
    EmptyAgentEdit,
    InvalidAgentColor,
    InvalidAgentName,
    UnsupportedImageType,
)
from apps.agents.factories import AgentFactory
from apps.agents.models import Agent, ProcessedEvent
from apps.agents.usecases import archive_agent, update_agent
from apps.boards.factories import BoardFactory
from apps.dispatches._routing_helpers import Workspace
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent as AgentRow


@pytest.fixture
def coder(db: None) -> "AgentRow":
    return AgentFactory.create(name="Coder", color="orange")


def _stored(agent: "AgentRow") -> tuple[str, str, int]:
    row = Agent.objects.get(pk=agent.pk)
    return row.name, row.color, row.revision


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateAgent:
    def test_a_person_sets_name_and_color(self, coder: "AgentRow") -> None:
        result = update_agent.execute(
            coder.workspace_id, coder.pk, name="  Coder   2 ", color=" Blue ", actor=a_person()
        )

        assert _stored(coder) == ("Coder 2", "blue", 1)
        assert (result.agent.pk, result.agent.name, result.changed) == (
            coder.pk,
            "Coder 2",
            ("name", "color"),
        )

    def test_a_field_left_out_keeps_its_value(self, coder: "AgentRow") -> None:
        update_agent.execute(coder.workspace_id, coder.pk, color="green", actor=a_person())

        assert _stored(coder) == ("Coder", "green", 1)

    def test_idempotent_same_values_change_nothing(self, coder: "AgentRow") -> None:
        result = update_agent.execute(
            coder.workspace_id, coder.pk, name="Coder", color="orange", actor=a_person()
        )

        assert result.changed == ()
        assert _stored(coder) == ("Coder", "orange", 0)

    def test_a_change_of_case_is_saved(self, coder: "AgentRow") -> None:
        update_agent.execute(coder.workspace_id, coder.pk, name="CODER", actor=a_person())

        assert _stored(coder) == ("CODER", "orange", 1)

    def test_rejects_a_name_taken_on_the_board_ignoring_case(self, coder: "AgentRow") -> None:
        other = AgentFactory.create(workspace_id=coder.workspace_id, name="Reviewer")

        with pytest.raises(AgentNameAlreadyTaken):
            update_agent.execute(coder.workspace_id, other.pk, name="coder", actor=a_person())

        assert _stored(other) == ("Reviewer", "orange", 0)

    def test_a_name_used_on_another_board_is_fine(self, coder: "AgentRow") -> None:
        board = BoardFactory.create(workspace_id=coder.workspace_id)
        elsewhere = AgentFactory.create(board=board, name="Reviewer")

        update_agent.execute(coder.workspace_id, elsewhere.pk, name="Coder", actor=a_person())

        assert _stored(elsewhere) == ("Coder", "orange", 1)

    @pytest.mark.parametrize(
        ("name", "color", "error"),
        [
            (" ", None, InvalidAgentName),
            ("x" * 41, None, InvalidAgentName),
            (None, "#ff0000", InvalidAgentColor),
            (None, None, EmptyAgentEdit),
        ],
    )
    def test_rejects_invalid_input_without_writing(
        self, coder: "AgentRow", name: str | None, color: str | None, error: type[Exception]
    ) -> None:
        with pytest.raises(error):
            update_agent.execute(coder.workspace_id, coder.pk, name=name, color=color, actor=None)

        assert _stored(coder) == ("Coder", "orange", 0)

    def test_an_agent_of_another_workspace_is_not_found(self, coder: "AgentRow") -> None:
        foreign = AgentFactory.create()

        with pytest.raises(AgentNotFound):
            update_agent.execute(coder.workspace_id, foreign.pk, name="Mine", actor=a_person())

        assert Agent.objects.get(pk=foreign.pk).name != "Mine"

    def test_an_archived_agent_is_not_edited(self, coder: "AgentRow") -> None:
        archive_agent.execute(coder.workspace_id, coder.pk, actor=a_person())

        with pytest.raises(AgentArchived):
            update_agent.execute(coder.workspace_id, coder.pk, name="Back", actor=a_person())

        assert _stored(coder)[0] == "Coder"

    def test_an_agent_edits_itself(self, coder: "AgentRow") -> None:
        update_agent.execute(
            coder.workspace_id,
            coder.pk,
            name="Coder v2",
            actor=Actor.agent(coder.pk),
            event=agent_event(coder.pk, "e1"),
        )

        assert _stored(coder) == ("Coder v2", "orange", 1)

    def test_an_agent_of_another_board_is_refused_and_its_event_is_not_used_up(
        self, coder: "AgentRow"
    ) -> None:
        board = BoardFactory.create(workspace_id=coder.workspace_id)
        outsider = AgentFactory.create(board=board)
        event = agent_event(outsider.pk, "e1")

        with pytest.raises(ActingAgentOnAnotherBoard):
            update_agent.execute(
                coder.workspace_id,
                coder.pk,
                name="Hijacked",
                actor=Actor.agent(outsider.pk),
                event=event,
            )

        assert _stored(coder) == ("Coder", "orange", 0)
        assert not ProcessedEvent.objects.filter(agent_id=outsider.pk).exists()

    def test_replay_with_the_same_event_id_answers_the_first_result(
        self, coder: "AgentRow"
    ) -> None:
        event = agent_event(coder.pk, "e1")
        first = update_agent.execute(
            coder.workspace_id, coder.pk, name="Coder v2", actor=Actor.agent(coder.pk), event=event
        )

        again = update_agent.execute(
            coder.workspace_id, coder.pk, name="Other", actor=Actor.agent(coder.pk), event=event
        )

        assert (again.agent.pk, again.changed) == (first.agent.pk, ("name",))
        assert _stored(coder) == ("Coder v2", "orange", 1)


@pytest.mark.integration
@pytest.mark.django_db
class TestPublishesAgentUpdated:
    @pytest.fixture
    def ws(self) -> Workspace:
        workspace = Workspace()
        workspace.turn(on=True)
        return workspace

    def test_one_event_with_each_change(self, ws: Workspace) -> None:
        update_agent.execute(ws.id, ws.worker.pk, name="Worker 2", color="pink", actor=ws.person)

        [row] = ws.rows()
        change = row.payload["change"]
        assert (row.event, row.agent_id) == ("agent.updated", ws.manager.id)
        assert change["subject"] == {"kind": "agent", "id": ws.worker.pk, "name": "Worker 2"}
        assert change["revision"] == 1
        assert change["details"] == {
            "name": {"from": ws.worker.name, "to": "Worker 2"},
            "color": {"from": ws.worker.color, "to": "pink"},
        }
        assert row.payload["mcp"] == {"tool": "list_agents", "arguments": {}}

    def test_an_edit_that_changes_nothing_publishes_nothing(self, ws: Workspace) -> None:
        update_agent.execute(ws.id, ws.worker.pk, name=ws.worker.name, actor=ws.person)

        assert ws.rows() == []

    def test_replay_publishes_once(self, ws: Workspace) -> None:
        # A replay names other values on purpose: only the claimed event_id
        # keeps it from changing (and publishing) again.
        actor = Actor.agent(ws.worker.pk)
        event = agent_event(ws.worker.pk, "e1")
        for color in ("pink", "slate"):
            update_agent.execute(ws.id, ws.worker.pk, color=color, actor=actor, event=event)

        assert [row.event for row in ws.rows()] == ["agent.updated"]


def _png(width: int = 300, height: int = 200) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (255, 0, 0)).save(buffer, "PNG")
    return buffer.getvalue()


def _stored_files(folder: Path) -> list[str]:
    """The avatar files in the test's storage, by name."""
    avatars = folder / "avatars"
    return sorted(path.name for path in avatars.iterdir()) if avatars.exists() else []


def _image_id(agent: "AgentRow") -> UUID | None:
    return Agent.objects.get(pk=agent.pk).image_id


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateAgentImage:
    """K219.2: the image goes through the same use case as name and color."""

    def test_sets_an_image_stored_with_its_id(
        self, coder: "AgentRow", attachments_storage: Path
    ) -> None:
        result = update_agent.execute(coder.workspace_id, coder.pk, image=_png(), actor=a_person())

        image_id = _image_id(coder)
        assert image_id is not None
        assert (result.agent.image_id, result.changed) == (image_id, ("image",))
        assert _stored_files(attachments_storage) == [f"{image_id}.webp"]
        stored = Image.open(attachments_storage / "avatars" / f"{image_id}.webp")
        assert (stored.format, stored.size) == ("WEBP", (256, 256))
        assert Agent.objects.get(pk=coder.pk).revision == 1

    def test_replacing_deletes_the_old_file_once_committed(
        self,
        coder: "AgentRow",
        attachments_storage: Path,
        django_capture_on_commit_callbacks: Any,
    ) -> None:
        update_agent.execute(coder.workspace_id, coder.pk, image=_png(), actor=a_person())
        old = _image_id(coder)

        with django_capture_on_commit_callbacks(execute=True):
            update_agent.execute(coder.workspace_id, coder.pk, image=_png(64, 64), actor=a_person())

        new = _image_id(coder)
        assert new not in (None, old)
        assert _stored_files(attachments_storage) == [f"{new}.webp"]

    def test_removing_clears_the_id_and_deletes_the_file(
        self,
        coder: "AgentRow",
        attachments_storage: Path,
        django_capture_on_commit_callbacks: Any,
    ) -> None:
        update_agent.execute(coder.workspace_id, coder.pk, image=_png(), actor=a_person())

        with django_capture_on_commit_callbacks(execute=True):
            result = update_agent.execute(coder.workspace_id, coder.pk, image=b"", actor=a_person())

        assert result.changed == ("image",)
        assert _image_id(coder) is None
        assert _stored_files(attachments_storage) == []

    def test_idempotent_removing_no_image_changes_nothing(self, coder: "AgentRow") -> None:
        result = update_agent.execute(coder.workspace_id, coder.pk, image=b"", actor=a_person())

        assert result.changed == ()
        assert _stored(coder) == ("Coder", "orange", 0)

    def test_an_invalid_file_is_refused_without_changing_the_agent(
        self, coder: "AgentRow", attachments_storage: Path
    ) -> None:
        with pytest.raises(UnsupportedImageType):
            update_agent.execute(
                coder.workspace_id,
                coder.pk,
                name="Renamed",
                image=b"<svg onload='alert(1)'/>",
                actor=a_person(),
            )

        assert _stored(coder) == ("Coder", "orange", 0)
        assert _image_id(coder) is None
        assert _stored_files(attachments_storage) == []

    def test_a_name_taken_writes_no_file(
        self, coder: "AgentRow", attachments_storage: Path
    ) -> None:
        AgentFactory.create(workspace_id=coder.workspace_id, name="Reviewer")

        with pytest.raises(AgentNameAlreadyTaken):
            update_agent.execute(
                coder.workspace_id, coder.pk, name="reviewer", image=_png(), actor=a_person()
            )

        assert _image_id(coder) is None
        assert _stored_files(attachments_storage) == []

    def test_without_storage_an_image_edit_is_refused(self, coder: "AgentRow") -> None:
        storages = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=storages), pytest.raises(AvatarsNotConfigured):
            update_agent.execute(coder.workspace_id, coder.pk, image=b"", actor=a_person())

    def test_replay_with_an_image_stores_one_file_and_publishes_once(
        self, attachments_storage: Path
    ) -> None:
        ws = Workspace()
        ws.turn(on=True)
        actor = Actor.agent(ws.worker.pk)
        event = agent_event(ws.worker.pk, "e1")

        first = update_agent.execute(ws.id, ws.worker.pk, image=_png(), actor=actor, event=event)
        again = update_agent.execute(ws.id, ws.worker.pk, image=_png(), actor=actor, event=event)

        image_id = _image_id(ws.worker)
        assert image_id is not None
        assert (again.agent.image_id, again.changed) == (first.agent.image_id, ("image",))
        assert _stored_files(attachments_storage) == [f"{image_id}.webp"]
        assert [row.event for row in ws.rows()] == ["agent.updated"]
        assert ws.rows()[0].payload["change"]["details"] == {
            "image": {"from": "", "to": str(image_id)}
        }
        assert Agent.objects.get(pk=ws.worker.pk).revision == 1
