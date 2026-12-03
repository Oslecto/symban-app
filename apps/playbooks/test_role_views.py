from typing import TYPE_CHECKING

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import a_workspace_with_a_board
from apps.playbooks._playbook_helpers import stored
from apps.playbooks.usecases import update_agent_role
from apps.workspaces.factories import MembershipFactory, UserFactory

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

    from apps.agents.models import Agent


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(
        workspace=a_workspace_with_a_board(),
        user=UserFactory.create(first_name="Ana", last_name="Lima"),
    ).user


@pytest.fixture
def coder(person: User) -> "Agent":
    return AgentFactory.create(workspace_id=person.membership.workspace_id, name="Coder")


def _save(agent: "Agent", *texts: str) -> None:
    for text in texts:
        update_agent_role.execute(
            agent.workspace_id, agent.pk, text, actor=Actor.person(UserFactory.create().pk)
        )


def _edit(
    client: Client, agent: "Agent", content: str, base_version: int, action: str = "save"
) -> "_MonkeyPatchedWSGIResponse":
    data = {"content": content, "base_version": base_version, "action": action}
    return client.post(f"/b/{agent.board_id}/settings/agents/{agent.pk}/role/edit/", data)


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentsPageRoleBlock:
    """The Role on the agent's page (K44.4; its modal before K409.2)."""

    def test_shows_the_start_of_each_role_and_a_link_to_it(
        self, client: Client, person: User, coder: "Agent"
    ) -> None:
        _save(coder, "# Coder\n- **ships** PRs\n- tests first\n- reviews\n- never merges")
        client.force_login(person)

        html = client.get(f"/b/{coder.board_id}/settings/agents/{coder.pk}/").content.decode()

        assert "<strong>ships</strong> PRs" in html
        assert "never merges" not in html
        assert f'href="/b/{coder.board_id}/settings/agents/{coder.pk}/role/"' in html
        assert "Open role (more)" in html

    def test_an_agent_without_a_role_invites_to_write_one(
        self, client: Client, person: User, coder: "Agent"
    ) -> None:
        client.force_login(person)

        html = client.get(f"/b/{coder.board_id}/settings/agents/{coder.pk}/").content.decode()

        assert "No role for Coder yet." in html
        assert f'href="/b/{coder.board_id}/settings/agents/{coder.pk}/role/edit/"' in html


@pytest.mark.integration
@pytest.mark.django_db
class TestRoleAccess:
    def test_anonymous_is_sent_to_login(self, client: Client, coder: "Agent") -> None:
        url = f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/"

        response = client.get(url)

        assert response.status_code == 302
        assert response["Location"] == f"/login/?next={url}"

    @pytest.mark.parametrize("path", ["role/", "role/edit/", "role/history/", "role/history/1/"])
    def test_an_agent_of_another_workspace_is_404(
        self, client: Client, person: User, path: str
    ) -> None:
        foreign = AgentFactory.create(name="Foreign")
        _save(foreign, "their secret role")
        client.force_login(person)

        response = client.get(f"/agents/{foreign.pk}/{path}")

        assert response.status_code == 404
        assert "their secret role" not in response.content.decode()

    def test_another_workspace_role_cannot_be_written_or_restored(
        self, client: Client, person: User
    ) -> None:
        foreign = AgentFactory.create()
        _save(foreign, "v1", "v2")
        client.force_login(person)

        assert _edit(client, foreign, "hijack", base_version=2).status_code == 404
        restore = client.post(
            f"/b/{foreign.board_id}/settings/agents/{foreign.pk}/role/history/1/restore/",
            {"base_version": 2},
        )
        assert restore.status_code == 404
        assert [row[1] for row in stored(foreign.workspace_id, foreign.pk)] == ["v1", "v2"]


@pytest.mark.integration
@pytest.mark.django_db
class TestRolePages:
    def test_read_page_renders_the_role_with_a_way_back_to_the_agent(
        self, client: Client, person: User, coder: "Agent"
    ) -> None:
        _save(coder, "# Coder\n\n- **one**")
        client.force_login(person)

        html = client.get(f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/").content.decode()

        assert "Role of Coder</h1>" in html
        assert "<strong>one</strong>" in html
        agent_page = f"/b/{coder.board_id}/settings/agents/{coder.pk}/"
        assert f'href="{agent_page}"' in html and "Back to Coder" in html
        assert f'href="/b/{coder.board_id}/settings/agents/{coder.pk}/role/edit/"' in html

    def test_an_empty_role_invites_to_write_one(
        self, client: Client, person: User, coder: "Agent"
    ) -> None:
        client.force_login(person)

        html = client.get(f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/").content.decode()

        assert "No role for Coder yet." in html
        assert "Write role" in html

    def test_saving_creates_the_next_version_by_the_person(
        self, client: Client, person: User, coder: "Agent"
    ) -> None:
        _save(coder, "v1")
        client.force_login(person)

        response = _edit(client, coder, "v2", base_version=1)

        assert response["Location"] == f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/"
        assert stored(coder.workspace_id, coder.pk)[1] == (2, "v2", "person", person.pk, None)
        assert "Role saved (version 2)." in client.get(response["Location"]).content.decode()

    def test_edit_page_names_the_agent_and_the_role_limit(
        self, client: Client, person: User, coder: "Agent"
    ) -> None:
        _save(coder, "v1")
        client.force_login(person)

        html = client.get(
            f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/edit/"
        ).content.decode()

        assert "Edit role of Coder</h1>" in html
        assert "/ 10,000 characters" in html
        assert 'name="base_version" value="1"' in html

    def test_preview_saves_nothing(self, client: Client, person: User, coder: "Agent") -> None:
        client.force_login(person)

        html = _edit(client, coder, "**draft**", base_version=0, action="preview").content.decode()

        assert "<strong>draft</strong>" in html
        assert stored(coder.workspace_id, coder.pk) == []

    def test_a_role_over_10000_characters_is_refused_and_kept(
        self, client: Client, person: User, coder: "Agent"
    ) -> None:
        client.force_login(person)

        response = _edit(client, coder, "x" * 10_001, base_version=0)

        html = response.content.decode()
        assert response.status_code == 422
        assert "The role must be at most 10,000 characters. Yours has 10,001." in html
        assert "x" * 10_001 + "</textarea>" in html
        assert stored(coder.workspace_id, coder.pk) == []

    def test_a_save_on_a_stale_version_is_refused_and_keeps_the_text(
        self, client: Client, person: User, coder: "Agent"
    ) -> None:
        _save(coder, "v1", "their v2")
        client.force_login(person)

        response = _edit(client, coder, "my text", base_version=1)

        html = response.content.decode()
        assert response.status_code == 409
        assert "The role changed while you were editing (now version 2" in html
        assert "my text</textarea>" in html
        assert len(stored(coder.workspace_id, coder.pk)) == 2

    def test_history_diff_and_restore(self, client: Client, person: User, coder: "Agent") -> None:
        _save(coder, "a", "a\nb")
        client.force_login(person)

        history = client.get(
            f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/history/"
        ).content.decode()
        diff = client.get(
            f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/history/2/"
        ).content.decode()
        response = client.post(
            f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/history/1/restore/",
            {"base_version": 2},
        )

        assert "Role of Coder history" in history
        assert f'href="/b/{coder.board_id}/settings/agents/{coder.pk}/role/history/1/"' in history
        assert '<span class="sr-only">Added: </span>b' in diff
        assert response["Location"] == f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/"
        assert stored(coder.workspace_id, coder.pk)[2] == (3, "a", "person", person.pk, 1)

    def test_a_missing_version_is_404(self, client: Client, person: User, coder: "Agent") -> None:
        client.force_login(person)

        assert (
            client.get(
                f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/history/1/"
            ).status_code
            == 404
        )
        restore = client.post(
            f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/history/1/restore/",
            {"base_version": 0},
        )
        assert restore.status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestRoleInTheBoardSettings:
    """K126: a role's own pages share the playbook templates; since K409.2
    they sit in the agent's board settings, under Agents (the role belongs
    to an agent), as the playbook does since K409.3."""

    @pytest.mark.parametrize("page", ["", "edit/", "history/", "history/1/"])
    def test_every_role_page_marks_agents_in_the_board_settings_nav(
        self, client: Client, person: User, coder: "Agent", page: str
    ) -> None:
        _save(coder, "v1")
        client.force_login(person)

        html = client.get(
            f"/b/{coder.board_id}/settings/agents/{coder.pk}/role/{page}"
        ).content.decode()

        agents = f"/b/{coder.board_id}/settings/agents/"
        assert f'<a href="{agents}" aria-current="true"' in html
        assert 'aria-label="AI and agents"' not in html

    def test_the_write_tab_saves_nothing(
        self, client: Client, person: User, coder: "Agent"
    ) -> None:
        client.force_login(person)

        response = _edit(client, coder, "draft", base_version=0, action="write")

        assert response.status_code == 200
        assert "draft</textarea>" in response.content.decode()
        assert stored(coder.workspace_id, agent_id=coder.pk) == []
