"""K57.2: each board has its own playbook; without a board_id a call
reads and writes the workspace's oldest board, as before K57."""

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.factories import AgentFactory
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.factories import BoardFactory
from apps.playbooks._playbook_helpers import revision_count
from apps.playbooks.domain.exceptions import PlaybookNeedsABoard, RevisionNotFound
from apps.playbooks.usecases import (
    get_playbook,
    get_playbook_board,
    get_playbook_change,
    list_playbook_revisions,
    revert_playbook,
    update_playbook,
)
from apps.workspaces.factories import WorkspaceFactory, a_person


def _two_boards() -> tuple[int, int, int]:
    """(workspace, oldest board, newer board)."""
    oldest = BoardFactory.create(name="Kanban IA")
    newer = BoardFactory.create(workspace=oldest.workspace, name="Security")
    return oldest.workspace_id, oldest.id, newer.id


@pytest.mark.integration
@pytest.mark.django_db
class TestPlaybookPerBoard:
    def test_editing_one_board_leaves_the_other_board_version_alone(self) -> None:
        workspace, oldest, newer = _two_boards()
        update_playbook.execute(workspace, "kanban v1", actor=a_person(), board_id=oldest)

        result = update_playbook.execute(workspace, "security v1", actor=a_person(), board_id=newer)

        assert (result.version, result.changed) == (1, True)
        first = get_playbook.execute(workspace, board_id=oldest)
        second = get_playbook.execute(workspace, board_id=newer)
        assert first is not None and second is not None
        assert (first.version, first.content) == (1, "kanban v1")
        assert (second.version, second.content) == (1, "security v1")

    def test_without_a_board_id_it_is_the_oldest_board_playbook(self) -> None:
        workspace, oldest, newer = _two_boards()
        update_playbook.execute(workspace, "security v1", actor=a_person(), board_id=newer)

        update_playbook.execute(workspace, "kanban v1", actor=a_person())

        current = get_playbook.execute(workspace)
        assert current is not None
        assert current.content == "kanban v1"
        assert get_playbook.execute(workspace, board_id=oldest) == current

    def test_history_change_and_revert_stay_on_their_board(self) -> None:
        workspace, oldest, newer = _two_boards()
        update_playbook.execute(workspace, "kanban v1", actor=a_person(), board_id=oldest)
        for text in ("security v1", "security v2"):
            update_playbook.execute(workspace, text, actor=a_person(), board_id=newer)

        history = list_playbook_revisions.execute(workspace, board_id=newer)
        change = get_playbook_change.execute(workspace, 2, board_id=newer)
        result = revert_playbook.execute(workspace, 1, actor=a_person(), board_id=newer)

        assert [summary.version for summary in history] == [2, 1]
        assert change.revision.content == "security v2"
        assert (result.version, result.reverted_from_version) == (3, 1)
        current = get_playbook.execute(workspace, board_id=newer)
        assert current is not None and current.content == "security v1"
        assert [s.version for s in list_playbook_revisions.execute(workspace)] == [1]
        with pytest.raises(RevisionNotFound):
            get_playbook_change.execute(workspace, 2, board_id=oldest)

    def test_a_board_of_another_workspace_is_not_found_and_nothing_is_saved(self) -> None:
        workspace, _, _ = _two_boards()
        foreign = BoardFactory.create()

        with pytest.raises(BoardNotFound):
            update_playbook.execute(workspace, "x", actor=a_person(), board_id=foreign.id)
        with pytest.raises(BoardNotFound):
            get_playbook.execute(workspace, board_id=foreign.id)

        assert revision_count() == 0

    def test_a_workspace_without_boards_has_no_playbook_to_read(self) -> None:
        workspace = WorkspaceFactory.create()

        with pytest.raises(PlaybookNeedsABoard):
            get_playbook.execute(workspace.pk)
        with pytest.raises(PlaybookNeedsABoard):
            list_playbook_revisions.execute(workspace.pk)

    def test_replay_on_a_board_is_one_version(self) -> None:
        workspace, _, newer = _two_boards()
        agent = AgentFactory.create(board_id=newer)
        event = agent_event(agent.pk, "evt-1")

        for _ in range(2):
            update_playbook.execute(
                workspace, "security v1", actor=Actor.agent(agent.pk), event=event, board_id=newer
            )

        assert revision_count() == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestGetPlaybookBoard:
    def test_names_the_board_asked_for(self) -> None:
        workspace, _, newer = _two_boards()

        board = get_playbook_board.execute(workspace, newer, agent_id=None, within=None)

        assert board is not None and (board.id, board.name) == (newer, "Security")

    def test_without_a_board_id_it_is_the_agent_board(self) -> None:
        workspace, _, newer = _two_boards()
        agent = AgentFactory.create(workspace_id=workspace, board_id=newer)

        board = get_playbook_board.execute(workspace, agent_id=agent.pk, within=None)

        assert board is not None and board.id == newer

    def test_a_board_id_wins_over_the_agent_board(self) -> None:
        workspace, oldest, newer = _two_boards()
        agent = AgentFactory.create(workspace_id=workspace, board_id=newer)

        board = get_playbook_board.execute(workspace, oldest, agent_id=agent.pk, within=None)

        assert board is not None and board.id == oldest

    def test_without_either_it_is_the_oldest_board(self) -> None:
        workspace, oldest, _ = _two_boards()

        board = get_playbook_board.execute(workspace, within=None)

        assert board is not None and board.id == oldest

    def test_a_workspace_without_boards_has_none(self) -> None:
        assert get_playbook_board.execute(WorkspaceFactory.create().pk, within=None) is None

    def test_a_board_or_an_agent_of_another_workspace_is_not_found(self) -> None:
        workspace, _, _ = _two_boards()

        with pytest.raises(BoardNotFound):
            get_playbook_board.execute(workspace, BoardFactory.create().id, within=None)
        with pytest.raises(AgentNotFound):
            get_playbook_board.execute(workspace, agent_id=AgentFactory.create().pk, within=None)
