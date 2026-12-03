from uuid import UUID, uuid4

import pytest
from django.conf import settings
from django.test import override_settings

from apps.agents.domain.exceptions import AvatarNotFound, AvatarsNotConfigured, InvalidToken
from apps.agents.factories import AgentFactory
from apps.agents.gateways import avatar_storage_gateway
from apps.agents.usecases import issue_workspace_token, open_avatar, open_avatar_with_token
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person


def _agent_with_image(content: bytes = b"webp bytes") -> tuple[int, UUID]:
    """An agent with a stored image: its workspace and the image id."""
    image_id = uuid4()
    agent = AgentFactory.create(image_id=image_id)
    avatar_storage_gateway.save(image_id, content)
    return agent.workspace_id, image_id


def _token(workspace_id: int) -> str:
    return issue_workspace_token.execute(workspace_id, "CI", actor=a_person()).raw


@pytest.mark.integration
@pytest.mark.django_db
class TestOpenAvatar:
    def test_opens_an_image_of_the_workspace(self) -> None:
        workspace_id, image_id = _agent_with_image(b"the image")

        with open_avatar.execute(workspace_id, image_id) as file:
            assert file.read() == b"the image"

    def test_an_archived_agent_keeps_its_image(self) -> None:
        # The history still shows it (K109).
        image_id = uuid4()
        agent = AgentFactory.create(image_id=image_id, archived_at="2026-11-01T00:00Z")
        avatar_storage_gateway.save(image_id, b"old")

        with open_avatar.execute(agent.workspace_id, image_id) as file:
            assert file.read() == b"old"

    def test_another_workspace_gets_not_found(self) -> None:
        _, image_id = _agent_with_image()

        with pytest.raises(AvatarNotFound, match=r"^Image not found\.$"):
            open_avatar.execute(WorkspaceFactory.create().id, image_id)

    def test_opens_a_persons_photo_of_the_workspace(self) -> None:
        # K219.3: people's photos live at the same route.
        image_id = uuid4()
        member = MembershipFactory.create(image_id=image_id)
        avatar_storage_gateway.save(image_id, b"a face")

        with open_avatar.execute(member.workspace_id, image_id) as file:
            assert file.read() == b"a face"

    def test_a_persons_photo_is_not_found_from_another_workspace(self) -> None:
        image_id = uuid4()
        MembershipFactory.create(image_id=image_id)
        avatar_storage_gateway.save(image_id, b"a face")

        with pytest.raises(AvatarNotFound):
            open_avatar.execute(WorkspaceFactory.create().id, image_id)

    def test_an_unknown_id_is_not_found(self) -> None:
        workspace_id, _ = _agent_with_image()

        with pytest.raises(AvatarNotFound):
            open_avatar.execute(workspace_id, uuid4())

    def test_without_storage_says_not_configured(self) -> None:
        workspace_id, image_id = _agent_with_image()
        storages = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=storages), pytest.raises(AvatarsNotConfigured):
            open_avatar.execute(workspace_id, image_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestOpenAvatarWithToken:
    def test_a_token_of_the_workspace_opens_it(self) -> None:
        workspace_id, image_id = _agent_with_image(b"the image")

        with open_avatar_with_token.execute(_token(workspace_id), image_id) as file:
            assert file.read() == b"the image"

    def test_a_token_of_another_workspace_gets_not_found(self) -> None:
        _, image_id = _agent_with_image()

        with pytest.raises(AvatarNotFound):
            open_avatar_with_token.execute(_token(WorkspaceFactory.create().id), image_id)

    def test_an_unknown_token_is_refused(self) -> None:
        _, image_id = _agent_with_image()

        with pytest.raises(InvalidToken):
            open_avatar_with_token.execute("sym_not-a-real-token", image_id)
