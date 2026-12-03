import pytest
from django.contrib.auth import authenticate

from apps.agents.domain.entities import AgentData
from apps.agents.domain.exceptions import InvalidToken
from apps.agents.usecases import authenticate_token, create_agent, list_agents
from apps.boards.domain.entities import BoardData
from apps.boards.factories import BoardFactory
from apps.boards.usecases import create_board, list_boards, list_columns, update_board
from apps.workspaces.domain.people import build_person
from apps.workspaces.factories import UserFactory
from apps.workspaces.usecases import get_current_workspace, list_members, seed_demo
from apps.workspaces.usecases.seed_demo import DEMO_AGENT, DEMO_BOARD, DEMO_EMAIL, DEMO_USERNAME

PASSWORD = "s3cret-demo"  # pragma: allowlist secret  # test-only password
NEW_PASSWORD = "another-pass"  # pragma: allowlist secret  # test-only password


def _workspace_id(email: str, password: str) -> int:
    user = authenticate(None, email=email, password=password)
    assert user is not None
    person = build_person(user.pk, "", "", user.get_username())
    return get_current_workspace.execute(person).pk


@pytest.mark.integration
@pytest.mark.django_db
class TestSeedDemo:
    def test_seeds_a_person_who_signs_in_by_email(self) -> None:
        seed = seed_demo.execute(PASSWORD)

        assert seed.email == DEMO_EMAIL
        user = authenticate(None, email=DEMO_EMAIL, password=PASSWORD)
        assert user is not None
        assert [m.person.id for m in list_members.execute(_workspace_id(DEMO_EMAIL, PASSWORD))] == [
            user.pk
        ]

    def test_seeds_a_dev_board_in_the_persons_workspace(self) -> None:
        seed = seed_demo.execute(PASSWORD)

        workspace_id = _workspace_id(DEMO_EMAIL, PASSWORD)
        assert [(b.id, b.name) for b in list_boards.execute(workspace_id, within=None)] == [
            (seed.board_id, DEMO_BOARD)
        ]
        assert [c.name for c in list_columns.execute(workspace_id, seed.board_id)] == [
            "Backlog",
            "In development",
            "In review",
            "QA",
            "Ready",
        ]

    def test_seeds_an_agent_whose_token_authenticates(self) -> None:
        seed = seed_demo.execute(PASSWORD)

        [agent] = list_agents.execute(_workspace_id(DEMO_EMAIL, PASSWORD), within=None)
        assert (agent.name, seed.agent_name) == (DEMO_AGENT, DEMO_AGENT)
        assert authenticate_token.execute(seed.token).agent_id == agent.pk

    def test_idempotent_seed_leaves_one_person_board_and_agent(self) -> None:
        first = seed_demo.execute(PASSWORD)
        second = seed_demo.execute(PASSWORD)

        workspace_id = _workspace_id(DEMO_EMAIL, PASSWORD)
        assert len(list_members.execute(workspace_id)) == 1
        assert [b.id for b in list_boards.execute(workspace_id, within=None)] == [first.board_id]
        assert second.board_id == first.board_id
        assert [a.name for a in list_agents.execute(workspace_id, within=None)] == [DEMO_AGENT]

    def test_replay_reissues_the_token_and_revokes_the_previous_one(self) -> None:
        first = seed_demo.execute(PASSWORD)
        second = seed_demo.execute(PASSWORD)

        assert second.token != first.token
        with pytest.raises(InvalidToken):
            authenticate_token.execute(first.token)
        authenticate_token.execute(second.token)

    def test_replay_with_a_new_password_replaces_the_old_one(self) -> None:
        seed_demo.execute(PASSWORD)
        seed_demo.execute(NEW_PASSWORD)

        assert authenticate(None, email=DEMO_EMAIL, password=PASSWORD) is None
        assert authenticate(None, email=DEMO_EMAIL, password=NEW_PASSWORD) is not None

    def test_a_board_whose_name_only_contains_demo_is_not_reused(self) -> None:
        seed_demo.execute(PASSWORD)
        workspace_id = _workspace_id(DEMO_EMAIL, PASSWORD)
        # Sorts before "Demo", so a substring match would pick it first.
        create_board.execute(workspace_id, BoardData(name="A Demo copy"))

        seed = seed_demo.execute(PASSWORD)

        names = {b.id: b.name for b in list_boards.execute(workspace_id, within=None)}
        assert names[seed.board_id] == DEMO_BOARD

    def test_reuses_a_board_named_like_the_demo_in_another_case(self) -> None:
        # Names are unique ignoring case: creating "Demo" next to "demo"
        # would raise BoardNameAlreadyTaken.
        seed_demo.execute(PASSWORD)
        workspace_id = _workspace_id(DEMO_EMAIL, PASSWORD)
        [board] = list_boards.execute(workspace_id, within=None)
        update_board.execute(workspace_id, board.id, "demo")

        seed = seed_demo.execute(PASSWORD)

        assert seed.board_id == board.id

    def test_reuses_an_agent_named_like_the_demo_in_another_case(self) -> None:
        user = UserFactory.create(username=DEMO_USERNAME)
        workspace_id = get_current_workspace.execute(
            build_person(user.pk, "", "", user.username)
        ).pk
        BoardFactory.create(workspace_id=workspace_id)  # an agent needs one (K57.1)
        other = create_agent.execute(workspace_id, AgentData(name="Another agent", color="green"))
        existing = create_agent.execute(workspace_id, AgentData(name="demo AGENT", color="blue"))

        seed = seed_demo.execute(PASSWORD)

        assert [a.pk for a in list_agents.execute(workspace_id, within=None)] == [
            other.pk,
            existing.pk,
        ]
        assert seed.agent_name == "demo AGENT"
