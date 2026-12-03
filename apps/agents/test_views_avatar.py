from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, override_settings

from apps.agents.factories import AgentFactory
from apps.agents.gateways import avatar_storage_gateway
from apps.agents.usecases import issue_workspace_token
from apps.workspaces.factories import MembershipFactory, a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent

IMAGE = b"RIFF\x00\x00\x00\x00WEBPVP8 stored bytes"


@pytest.fixture
def agent(db: None) -> "Agent":
    """An agent with a stored image, in a workspace of its own."""
    image_id = uuid4()
    avatar_storage_gateway.save(image_id, IMAGE)
    return AgentFactory.create(image_id=image_id)


@pytest.fixture
def image_id(agent: "Agent") -> UUID:
    assert agent.image_id is not None
    return agent.image_id


@pytest.fixture
def member(agent: "Agent") -> User:
    """A person signed in to the agent's workspace."""
    return MembershipFactory.create(workspace_id=agent.workspace_id).user


def _url(image_id: UUID) -> str:
    return f"/avatars/{image_id}.webp"


@pytest.mark.integration
@pytest.mark.django_db
class TestAvatarView:
    def test_a_member_of_the_workspace_gets_the_image(
        self, client: Client, member: User, image_id: UUID
    ) -> None:
        client.force_login(member)

        response = client.get(_url(image_id))

        assert (response.status_code, b"".join(response.streaming_content)) == (200, IMAGE)  # type: ignore[attr-defined] # a FileResponse streams
        assert (
            response["Content-Type"],
            response["Cache-Control"],
            response["X-Content-Type-Options"],
        ) == ("image/webp", "private, max-age=31536000, immutable", "nosniff")

    def test_a_member_of_another_workspace_gets_404(self, client: Client, image_id: UUID) -> None:
        client.force_login(MembershipFactory.create().user)

        assert client.get(_url(image_id)).status_code == 404

    def test_an_unknown_image_is_404(self, client: Client, member: User, image_id: UUID) -> None:
        client.force_login(member)

        assert client.get(_url(uuid4())).status_code == 404

    def test_an_anonymous_visitor_goes_to_the_login_page(
        self, client: Client, image_id: UUID
    ) -> None:
        response = client.get(_url(image_id))

        assert (response.status_code, response["Location"]) == (
            302,
            f"/login/?next={_url(image_id)}",
        )

    def test_a_workspace_token_downloads_it(
        self, client: Client, agent: "Agent", image_id: UUID
    ) -> None:
        token = issue_workspace_token.execute(agent.workspace_id, "CI", actor=a_person()).raw

        response = client.get(_url(image_id), headers={"Authorization": f"Bearer {token}"})

        assert (response.status_code, b"".join(response.streaming_content)) == (200, IMAGE)  # type: ignore[attr-defined] # a FileResponse streams

    def test_a_bad_token_is_404(self, client: Client, image_id: UUID) -> None:
        response = client.get(_url(image_id), headers={"Authorization": "Bearer sym_nope"})

        assert response.status_code == 404

    def test_without_storage_it_is_404(self, client: Client, member: User, image_id: UUID) -> None:
        client.force_login(member)
        storages = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=storages):
            assert client.get(_url(image_id)).status_code == 404

    def test_only_reads(self, client: Client, member: User, image_id: UUID) -> None:
        client.force_login(member)

        assert client.post(_url(image_id)).status_code == 405
