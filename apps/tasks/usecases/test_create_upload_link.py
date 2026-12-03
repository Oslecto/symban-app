from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard, EventIdUsedByAnotherAction
from apps.agents.factories import AgentFactory
from apps.agents.models import ProcessedEvent
from apps.boards.factories import BoardFactory
from apps.tasks._upload_link_helpers import Place, a_place
from apps.tasks.domain.exceptions import AttachmentsNotConfigured, TaskNotFound
from apps.tasks.domain.upload_links import UPLOAD_LINK_TTL, link_token, token_digest
from apps.tasks.models import UploadLink
from apps.tasks.usecases import add_comment, create_upload_link


@pytest.fixture
def place(db: None, attachments_storage: Path) -> Place:
    return a_place()


def _create(place: Place, event_id: str = "evt-1") -> create_upload_link.UploadLink:
    return create_upload_link.execute(
        place.auth, place.task.id, actor=place.actor, event=place.event(event_id)
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateUploadLink:
    def test_stores_the_link_with_its_digest_agent_and_credential(self, place: Place) -> None:
        before = timezone.now()

        link = _create(place)

        row = UploadLink.objects.get()
        assert link.token == link_token(settings.SECRET_KEY, row.pk)
        assert row.token_digest == token_digest(link.token)
        assert (row.task_id, row.workspace_id, row.agent_id) == (
            place.task.id,
            place.workspace_id,
            place.actor.id,
        )
        assert (row.credential_kind, row.credential_id) == ("oauth", place.auth.credential_id)
        assert (row.credential_person_id, row.credential_agent_id) == (place.person_id, None)
        assert (row.used_at, row.attachment_id) == (None, None)
        assert before + UPLOAD_LINK_TTL <= row.expires_at <= timezone.now() + UPLOAD_LINK_TTL
        assert (link.task_id, link.expires_at, link.path) == (
            place.task.id,
            row.expires_at,
            f"/upload/{link.token}",
        )

    def test_replay_returns_the_same_link_and_stores_nothing(self, place: Place) -> None:
        first = _create(place)

        again = _create(place)

        assert again == first
        assert UploadLink.objects.count() == 1

    def test_a_new_event_id_makes_a_new_link(self, place: Place) -> None:
        first = _create(place, "evt-1")

        second = _create(place, "evt-2")

        assert second.token != first.token
        assert UploadLink.objects.count() == 2

    def test_an_event_id_spent_by_another_action_is_refused(self, place: Place) -> None:
        add_comment.execute(
            place.workspace_id, place.task.id, "hi", actor=place.actor, event=place.event()
        )

        with pytest.raises(EventIdUsedByAnotherAction):
            _create(place)

        assert UploadLink.objects.count() == 0

    def test_refuses_a_task_of_another_workspace(self, place: Place) -> None:
        other = a_place()

        with pytest.raises(TaskNotFound):
            create_upload_link.execute(
                place.auth, other.task.id, actor=place.actor, event=place.event()
            )

        assert UploadLink.objects.count() == 0
        assert not ProcessedEvent.objects.exists()

    def test_refuses_an_agent_of_another_board(self, place: Place) -> None:
        elsewhere = BoardFactory.create(workspace_id=place.workspace_id)
        stranger = AgentFactory.create(workspace_id=place.workspace_id, board=elsewhere)

        with pytest.raises(ActingAgentOnAnotherBoard):
            create_upload_link.execute(
                place.auth, place.task.id, actor=Actor.agent(stranger.pk), event=place.event()
            )

        assert UploadLink.objects.count() == 0

    def test_refuses_when_attachments_are_not_configured(self, place: Place) -> None:
        storages = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=storages), pytest.raises(AttachmentsNotConfigured):
            _create(place)

        assert UploadLink.objects.count() == 0

    def test_the_link_lives_minutes(self) -> None:
        assert timedelta(minutes=1) < UPLOAD_LINK_TTL <= timedelta(minutes=15)
