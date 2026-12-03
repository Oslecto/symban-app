"""K409.2: a board's Agents in its settings and an agent's page, in place
of the "AI & agents" Agents page and its modals (K121.4). The pages call
the same use cases as the MCP tools (create_agent, update_agent,
archive_agent, unarchive_agent, the role ones), so parity is unchanged;
the old addresses answer 301, except /agents/: its target depends on the
person, so it answers 302 (K425)."""

import re

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.factories import AgentFactory
from apps.agents.models import Agent
from apps.boards.factories import BoardFactory
from apps.boards.models import Board
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.playbooks.usecases import update_agent_role
from apps.workspaces.factories import MembershipFactory, a_person
from core.last_board import LAST_BOARD_SESSION_KEY

BACK, NEXT = "\u2039", "\u203a"  # the chevrons the page draws, as ruff wants them


@pytest.fixture
def board(db: None) -> Board:
    return BoardFactory.create(name="Sales")


@pytest.fixture
def person(board: Board) -> User:
    return MembershipFactory.create(workspace=board.workspace).user


@pytest.fixture
def coder(board: Board) -> Agent:
    return AgentFactory.create(board=board, name="Coder", color="blue")


@pytest.fixture
def client_in(client: Client, person: User) -> Client:
    client.force_login(person)
    return client


def _get(client: Client, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200, response.status_code
    return response.content.decode()


def _agents(board: Board) -> str:
    return f"/b/{board.id}/settings/agents/"


def _agent(board: Board, agent: Agent) -> str:
    return f"/b/{board.id}/settings/agents/{agent.id}/"


def _nav(page: str) -> str:
    start = page.index('<nav aria-label="Settings of Sales"')
    return page[start : page.index("</nav>", start)]


def _crumbs(page: str) -> list[str]:
    start = page.index('<nav aria-label="Breadcrumb"')
    nav = page[start : page.index("</nav>", start)]
    steps = [" ".join(text.split()) for text in re.findall(r">([^<>]+)</(?:a|span)>", nav)]
    return [step for step in steps if step != NEXT]


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardAgents:
    def test_lists_the_board_s_agents_each_a_link_to_its_page(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        update_agent_role.execute(
            board.workspace_id, coder.id, "# Coder\nWrites the code in small PRs.", actor=a_person()
        )
        AgentFactory.create(board=BoardFactory.create(workspace=board.workspace), name="Away")

        page = _get(client_in, _agents(board))

        assert "<title>Agents · Sales settings · Symban</title>" in page
        rows = re.findall(r'<a id="agent-(\d+)" href="([^"]+)" class="agent-row">', page)
        assert rows == [(str(coder.id), _agent(board, coder))]
        # K425: the row's excerpt leaves the role's title out.
        assert ">Writes the code in small PRs.\n</span>" in page
        assert "Away" not in page
        current = re.findall(r'<a href="([^"]+)" aria-current="page"', _nav(page))
        assert current == [_agents(board)]
        assert _crumbs(page) == ["Settings", "Boards", "Sales", "Agents"]

    def test_an_empty_board_says_what_an_agent_is_and_the_mcp_way(
        self, client_in: Client, board: Board
    ) -> None:
        page = _get(client_in, _agents(board))

        assert "No agents on Sales yet." in page
        assert "<code" in page and "create_agent</code>" in page

    def test_new_agent_is_closed_until_asked_and_goes_on_to_its_page(
        self, client_in: Client, board: Board
    ) -> None:
        page = _get(client_in, _agents(board))
        assert re.search(r'<details id="new-agent" class=', page)

        response = client_in.post(_agents(board), {"name": "Scout", "color": "green"})

        agent = Agent.objects.get(name="Scout")
        assert (agent.board_id, agent.color) == (board.id, "green")
        assert (response.status_code, response["Location"]) == (302, _agent(board, agent))
        assert "Scout created." in _get(client_in, response["Location"])

    def test_a_refused_name_comes_back_in_the_open_form(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        response = client_in.post(_agents(board), {"name": "coder", "color": "green"})

        assert response.status_code == 422
        page = response.content.decode()
        assert '<details id="new-agent" open' in page
        assert 'id="new-agent-error"' in page
        assert 'value="coder"' in page
        assert Agent.objects.filter(board=board).count() == 1

    def test_archived_agents_are_apart_with_restore(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        client_in.post(f"/agents/{coder.id}/archive/")

        page = _get(client_in, _agents(board))

        assert 'class="agent-row"' not in page
        assert "Archived (1)" in page
        assert f'action="/agents/{coder.id}/restore/"' in page

    def test_a_board_of_another_workspace_is_404(self, client_in: Client) -> None:
        theirs = BoardFactory.create()

        assert client_in.get(_agents(theirs)).status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentPage:
    def test_shows_profile_role_connection_and_archive_in_order(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        page = _get(client_in, _agent(board, coder))

        assert "<title>Coder · Agents · Sales settings · Symban</title>" in page
        # The sections' headings; the confirmations' (an <h2> each) end in "?".
        headings = [h for h in re.findall(r"<h2 [^>]*>([^<]+)</h2>", page) if "?" not in h]
        assert headings == ["Profile", "Role", "Connection", "Archive"]
        assert f'action="/agents/{coder.id}/edit/"' in page
        assert 'id="edit-name" name="name" value="Coder"' in page
        assert f'href="/b/{board.id}/settings/agents/{coder.id}/role/edit/"' in page
        assert 'commandfor="confirm-archive-' + str(coder.id) + '"' in page
        assert _crumbs(page) == ["Settings", "Boards", "Sales", "Agents", "Coder"]
        assert re.findall(r'<a href="([^"]+)" aria-current="true"', _nav(page)) == [_agents(board)]
        assert re.search(
            rf'<a href="{_agents(board)}" class="[^"]*md:hidden[^"]*">{BACK} Agents</a>', page
        )

    def test_the_webhook_manager_cannot_be_archived(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        WorkspaceWebhookFactory.create(workspace=board.workspace, manager_agent=coder)

        page = _get(client_in, _agent(board, coder))

        assert "Handles the workspace notifications." in page
        assert f'commandfor="confirm-archive-{coder.id}"' not in page

    def test_an_agent_of_another_board_is_404(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        other = BoardFactory.create(workspace=board.workspace)

        assert client_in.get(f"/b/{other.id}/settings/agents/{coder.id}/").status_code == 404

    def test_saving_the_profile_comes_back_to_the_page(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        response = client_in.post(f"/agents/{coder.id}/edit/", {"name": "Dev", "color": "pink"})

        assert (response.status_code, response["Location"]) == (302, _agent(board, coder))
        coder.refresh_from_db()
        assert (coder.name, coder.color) == ("Dev", "pink")

    def test_a_refused_name_comes_back_on_the_page(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        response = client_in.post(f"/agents/{coder.id}/edit/", {"name": " ", "color": "pink"})

        assert response.status_code == 422
        page = response.content.decode()
        assert 'id="edit-error"' in page and 'aria-invalid="true"' in page
        assert "<h2 " in page and ">Profile</h2>" in page

    def test_archive_goes_to_the_board_s_agents_and_restore_back_to_the_agent(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        archived = client_in.post(f"/agents/{coder.id}/archive/")
        assert (archived.status_code, archived["Location"]) == (302, _agents(board))

        page = _get(client_in, _agent(board, coder))
        assert "Coder is archived." in page

        restored = client_in.post(f"/agents/{coder.id}/restore/")
        assert (restored.status_code, restored["Location"]) == (302, _agent(board, coder))
        coder.refresh_from_db()
        assert coder.archived_at is None


@pytest.mark.integration
@pytest.mark.django_db
class TestRolePages:
    @pytest.mark.parametrize(
        ("path", "crumbs"),
        [
            ("", ["Role"]),
            ("edit/", ["Role", "Edit"]),
            ("history/", ["Role", "History"]),
        ],
    )
    def test_sit_under_the_agent_in_the_board_s_settings(
        self, client_in: Client, board: Board, coder: Agent, path: str, crumbs: list[str]
    ) -> None:
        page = _get(client_in, f"{_agent(board, coder)}role/{path}")

        assert _crumbs(page) == ["Settings", "Boards", "Sales", "Agents", "Coder", *crumbs]
        assert re.findall(r'<a href="([^"]+)" aria-current="true"', _nav(page)) == [_agents(board)]

    def test_saving_the_role_comes_back_to_it(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        role = f"{_agent(board, coder)}role/"

        response = client_in.post(f"{role}edit/", {"content": "# Codes", "base_version": 0})

        assert (response.status_code, response["Location"]) == (302, role)

    def test_an_agent_of_another_board_is_404(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        other = BoardFactory.create(workspace=board.workspace)

        response = client_in.get(f"/b/{other.id}/settings/agents/{coder.id}/role/")

        assert response.status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestOldAddresses:
    def test_an_agent_s_modal_moved_to_its_page(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        response = client_in.get(f"/agents/?edit={coder.id}")

        assert (response.status_code, response["Location"]) == (302, _agent(board, coder))

    def test_a_board_s_agents_moved_to_its_settings(
        self, client_in: Client, board: Board, person: User
    ) -> None:
        other = BoardFactory.create(workspace=board.workspace)

        response = client_in.get(f"/agents/?board={other.id}")

        assert (response.status_code, response["Location"]) == (302, _agents(other))

    def test_the_list_opens_the_board_last_opened(self, client_in: Client, board: Board) -> None:
        other = BoardFactory.create(workspace=board.workspace)
        session = client_in.session
        session[LAST_BOARD_SESSION_KEY] = other.id
        session.save()

        assert client_in.get("/agents/")["Location"] == _agents(other)

    @pytest.mark.parametrize("query", ["", "?edit=999999", "?board=999999", "?edit=²"])
    def test_else_the_first_board(self, client_in: Client, board: Board, query: str) -> None:
        response = client_in.get(f"/agents/{query}")

        assert (response.status_code, response["Location"]) == (302, _agents(board))

    def test_an_agent_out_of_reach_is_not_named(self, client_in: Client, board: Board) -> None:
        theirs = AgentFactory.create(name="Secret")

        response = client_in.get(f"/agents/?edit={theirs.id}&board={theirs.board_id}")

        assert response["Location"] == _agents(board)

    @pytest.mark.parametrize("rest", ["", "edit/", "history/", "history/2/"])
    def test_the_role_pages_moved_under_the_agent(
        self, client_in: Client, board: Board, coder: Agent, rest: str
    ) -> None:
        response = client_in.get(f"/agents/{coder.id}/role/{rest}")

        assert (response.status_code, response["Location"]) == (
            301,
            f"{_agent(board, coder)}role/{rest}",
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestSettingsIndex:
    def test_lists_agents_with_their_names(
        self, client_in: Client, board: Board, coder: Agent
    ) -> None:
        AgentFactory.create(board=board, name="Review")

        page = _get(client_in, f"/b/{board.id}/settings/")

        listed = page[page.index('<ul aria-label="Sections"') :]
        assert f'href="{_agents(board)}"' in listed
        assert "Coder, Review" in listed or "Review, Coder" in listed
