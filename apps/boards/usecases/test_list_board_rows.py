import pytest

from apps.agents.factories import AgentFactory
from apps.boards._access_helpers import Team, squad, team
from apps.boards.domain.access import BoardVisibility, TeamChoice, Viewer
from apps.boards.domain.board_rows import BoardRow, YourAccess
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_board_rows, set_board_visibility, update_board
from apps.workspaces.factories import a_person


def _rows(t: Team, person_id: int | None, **kwargs: bool) -> dict[str, BoardRow]:
    rows = list_board_rows.execute(Viewer(t.workspace_id, person_id=person_id), **kwargs)
    return {row.name: row for row in rows}


def _board(t: Team, name: str, visibility: BoardVisibility, by: int) -> int:
    data = BoardData(name=name, visibility=visibility)
    return create_board.execute(t.workspace_id, data, actor=t.as_(by)).id


@pytest.mark.integration
@pytest.mark.django_db
class TestListBoardRows:
    def test_a_workspace_board_is_everyone_s_and_its_creator_manages_it(self) -> None:
        t = team()

        rows = list_board_rows.execute(Viewer(t.workspace_id, person_id=t.creator))

        assert rows == [
            BoardRow(
                id=t.board_id,
                name="Plans",
                archived_at=None,
                visibility=BoardVisibility.WORKSPACE,
                team=None,
                people_count=3,
                your_access=YourAccess.WORKSPACE,
                can_manage=True,
            )
        ]

    def test_a_member_sees_only_the_boards_they_open_and_reads_them(self) -> None:
        t = team()
        _board(t, "Secret", BoardVisibility.PRIVATE, by=t.creator)

        rows = _rows(t, t.member)

        assert list(rows) == ["Plans"]
        assert rows["Plans"].can_manage is False

    def test_the_owner_sees_a_private_board_as_owner_access(self) -> None:
        t = team()
        _board(t, "Secret", BoardVisibility.PRIVATE, by=t.creator)

        secret = _rows(t, t.owner)["Secret"]

        assert (secret.your_access, secret.people_count, secret.can_manage) == (
            YourAccess.OWNER,
            1,
            True,
        )

    def test_a_team_board_names_its_team_and_counts_it(self) -> None:
        t = team(BoardVisibility.PRIVATE)
        growth = squad(t)
        set_board_visibility.execute(
            t.workspace_id,
            t.board_id,
            BoardVisibility.TEAM,
            actor=t.as_(t.owner),
            team_id=growth.team_id,
        )

        plans = _rows(t, growth.teammate)["Plans"]

        assert plans.team == TeamChoice(id=growth.team_id, name="Growth")
        assert (plans.visibility, plans.people_count) == (BoardVisibility.TEAM, 3)
        assert (plans.your_access, plans.can_manage) == (YourAccess.TEAM_MEMBER, False)

    def test_the_leader_sees_the_team_s_private_board_as_leader_access(self) -> None:
        t = team(BoardVisibility.PRIVATE)
        growth = squad(t)
        set_board_visibility.execute(
            t.workspace_id,
            t.board_id,
            BoardVisibility.PRIVATE,
            actor=t.as_(t.owner),
            team_id=growth.team_id,
        )

        plans = _rows(t, growth.leader)["Plans"]

        assert (plans.your_access, plans.can_manage, plans.people_count) == (
            YourAccess.LEADER,
            True,
            2,
        )
        assert "Plans" not in _rows(t, growth.teammate)

    def test_lists_the_archived_too_unless_told_which(self) -> None:
        t = team()
        old = _board(t, "Old", BoardVisibility.WORKSPACE, by=t.creator)
        update_board.execute(t.workspace_id, old, archived=True, actor=a_person())

        every = _rows(t, t.member)
        archived = _rows(t, t.member, archived=True)
        active = _rows(t, t.member, archived=False)

        assert (list(every), list(archived), list(active)) == (["Old", "Plans"], ["Old"], ["Plans"])
        assert every["Old"].archived_at is not None

    def test_an_agent_token_sees_its_own_private_board_as_the_agent(self) -> None:
        t = team(BoardVisibility.PRIVATE)
        agent = AgentFactory.create(workspace_id=t.workspace_id, board_id=t.board_id)

        rows = list_board_rows.execute(Viewer(t.workspace_id, agent_id=agent.id))

        assert [(row.name, row.your_access, row.can_manage) for row in rows] == [
            ("Plans", YourAccess.AGENT, False)
        ]
