import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.tasks._upload_link_helpers import Place, a_place
from apps.tasks.gateways import upload_link_gateway
from apps.tasks.models import UploadLink


@pytest.fixture
def place(db: None) -> Place:
    return a_place()


def _link(place: Place, digest: str = "d1", minutes: int = 10) -> UploadLink:
    return upload_link_gateway.create(
        uuid.uuid4(),
        token_digest=digest,
        task_id=place.task.id,
        agent_id=place.actor.id,
        auth=place.auth,
        expires_at=timezone.now() + timedelta(minutes=minutes),
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestSpend:
    def test_spends_an_unused_link_once(self, place: Place) -> None:
        link = _link(place)
        now = timezone.now()

        spent = upload_link_gateway.spend("d1", now)
        again = upload_link_gateway.spend("d1", now)

        assert spent is not None
        assert (spent.pk, spent.used_at) == (link.pk, now)
        assert again is None

    def test_does_not_spend_an_expired_link(self, place: Place) -> None:
        _link(place, minutes=-1)

        assert upload_link_gateway.spend("d1", timezone.now()) is None
        assert UploadLink.objects.get().used_at is None

    def test_does_not_spend_an_unknown_digest(self, place: Place) -> None:
        _link(place)

        assert upload_link_gateway.spend("other", timezone.now()) is None
        assert UploadLink.objects.get().used_at is None


@pytest.mark.integration
@pytest.mark.django_db
class TestCredential:
    def test_gives_back_the_oauth_credential(self, place: Place) -> None:
        assert upload_link_gateway.credential(_link(place)) == place.auth

    def test_gives_back_an_agent_token(self, place: Place) -> None:
        agent = AgentFactory.create(workspace_id=place.workspace_id, board=place.task.board)
        auth = AuthContext.for_agent_token(place.workspace_id, 42, agent.pk)
        link = upload_link_gateway.create(
            uuid.uuid4(),
            token_digest="d2",
            task_id=place.task.id,
            agent_id=agent.pk,
            auth=auth,
            expires_at=timezone.now(),
        )

        assert upload_link_gateway.credential(link) == auth
