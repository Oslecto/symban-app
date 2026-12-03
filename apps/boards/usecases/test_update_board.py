import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard
from apps.agents.factories import AgentFactory
from apps.boards.domain.card_fields import FieldInput, FieldSpec, FieldType
from apps.boards.domain.entities import BoardData, UpdatedBoard
from apps.boards.domain.exceptions import (
    ArchivedBoardHasName,
    BoardArchived,
    BoardChangeRequired,
    BoardNameAlreadyTaken,
    BoardNotFound,
    InvalidBoardName,
    LastActiveBoard,
)
from apps.boards.usecases import (
    create_board,
    get_board,
    get_watch_key,
    list_board_fields,
    update_board,
)
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateBoard:
    def test_stores_the_normalized_name(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        renamed = update_board.execute(workspace_id, board.id, "  Inside   sales ")

        assert renamed.name == "Inside sales"
        assert get_board.execute(workspace_id, board.id).name == "Inside sales"

    def test_replay_lands_in_the_same_state(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        for _ in range(2):
            update_board.execute(workspace_id, board.id, "Inside sales")

        assert get_board.execute(workspace_id, board.id).name == "Inside sales"

    def test_may_change_only_the_case_of_its_own_name(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="sales"))

        assert update_board.execute(workspace_id, board.id, "Sales").name == "Sales"

    def test_rejects_the_name_of_another_board_and_keeps_its_own(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        create_board.execute(workspace_id, BoardData(name="Dev"))
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        with pytest.raises(BoardNameAlreadyTaken):
            update_board.execute(workspace_id, board.id, "DEV")

        assert get_board.execute(workspace_id, board.id).name == "Sales"

    def test_rejects_a_blank_name(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        with pytest.raises(InvalidBoardName):
            update_board.execute(workspace_id, board.id, "  ")

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))

        with pytest.raises(BoardNotFound):
            update_board.execute(WorkspaceFactory.create().id, theirs.id, "Mine now")

        assert get_board.execute(theirs.workspace_id, theirs.id).name == "Secret"

    def test_without_a_change_is_refused(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        with pytest.raises(
            BoardChangeRequired, match="Give a new name, archived, fields or rotate_watch_url"
        ):
            update_board.execute(workspace_id, board.id, None)

        assert get_board.execute(workspace_id, board.id).name == "Sales"

    def test_replay_of_an_event_returns_the_first_result_and_changes_nothing(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        event = agent_event(AgentFactory.create(board=board).id, "evt-1")
        first = update_board.execute(workspace_id, board.id, "Inside sales", event=event)
        update_board.execute(workspace_id, board.id, "Sales")

        replayed = update_board.execute(workspace_id, board.id, "Inside sales", event=event)

        assert (first.id, first.name) == (board.id, "Inside sales")
        assert (replayed.id, replayed.name) == (board.id, "Inside sales")
        assert get_board.execute(workspace_id, board.id).name == "Sales"


def _two_boards() -> tuple[int, int, int]:
    """A workspace, the board to archive and another active board."""
    workspace_id = WorkspaceFactory.create().id
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    other = create_board.execute(workspace_id, BoardData(name="Dev"))
    return workspace_id, board.id, other.id


def _archived(workspace_id: int, board_id: int) -> bool:
    return get_board.execute(workspace_id, board_id).archived_at is not None


@pytest.mark.integration
@pytest.mark.django_db
class TestArchive:
    """K157.5: archived on update_board archives or restores the board."""

    def test_archives_the_board_and_stamps_who(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        person = a_person()

        result = update_board.execute(workspace_id, board_id, archived=True, actor=person)

        assert result == UpdatedBoard(id=board_id, name="Sales", archived=True, changed=True)
        board = get_board.execute(workspace_id, board_id)
        assert (board.archived_at is not None, board.archived_by_person_id) == (True, person.id)

    def test_idempotent_archive_twice_is_one_archive(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        update_board.execute(workspace_id, board_id, archived=True, actor=a_person())
        stamped = get_board.execute(workspace_id, board_id).archived_at

        again = update_board.execute(workspace_id, board_id, archived=True, actor=a_person())

        assert again == UpdatedBoard(id=board_id, name="Sales", archived=True, changed=False)
        assert get_board.execute(workspace_id, board_id).archived_at == stamped

    def test_unarchive_restores_the_board(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        update_board.execute(workspace_id, board_id, archived=True, actor=a_person())

        result = update_board.execute(workspace_id, board_id, archived=False, actor=a_person())

        assert result == UpdatedBoard(id=board_id, name="Sales", archived=False, changed=True)
        assert not _archived(workspace_id, board_id)

    def test_unarchive_of_an_active_board_changes_nothing(self) -> None:
        workspace_id, board_id, _ = _two_boards()

        result = update_board.execute(workspace_id, board_id, archived=False, actor=a_person())

        assert result == UpdatedBoard(id=board_id, name="Sales", archived=False, changed=False)

    def test_the_last_active_board_is_refused(self) -> None:
        workspace_id, board_id, other_id = _two_boards()
        update_board.execute(workspace_id, other_id, archived=True, actor=a_person())

        with pytest.raises(LastActiveBoard, match="A workspace keeps at least one active board"):
            update_board.execute(workspace_id, board_id, archived=True, actor=a_person())

        assert not _archived(workspace_id, board_id)

    def test_a_rename_of_an_archived_board_is_refused(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        update_board.execute(workspace_id, board_id, archived=True, actor=a_person())

        with pytest.raises(BoardArchived, match="Unarchive it first") as raised:
            update_board.execute(workspace_id, board_id, "Deals", actor=a_person())

        assert raised.value.board_id == board_id
        assert get_board.execute(workspace_id, board_id).name == "Sales"

    def test_unarchive_and_rename_in_one_call(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        update_board.execute(workspace_id, board_id, archived=True, actor=a_person())

        result = update_board.execute(
            workspace_id, board_id, "Deals", archived=False, actor=a_person()
        )

        assert result == UpdatedBoard(id=board_id, name="Deals", archived=False, changed=True)
        assert get_board.execute(workspace_id, board_id).name == "Deals"

    def test_rename_and_archive_in_one_call(self) -> None:
        workspace_id, board_id, _ = _two_boards()

        result = update_board.execute(
            workspace_id, board_id, "Deals", archived=True, actor=a_person()
        )

        assert result == UpdatedBoard(id=board_id, name="Deals", archived=True, changed=True)
        assert _archived(workspace_id, board_id)

    def test_the_name_of_an_archived_board_stays_reserved(self) -> None:
        workspace_id, board_id, other_id = _two_boards()
        update_board.execute(workspace_id, board_id, archived=True, actor=a_person())

        with pytest.raises(ArchivedBoardHasName, match="An archived board already has this name"):
            update_board.execute(workspace_id, other_id, "sales", actor=a_person())

    def test_an_agent_of_the_board_archives_and_unarchives_it(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        agent = Actor.agent(AgentFactory.create(board_id=board_id).id)

        update_board.execute(workspace_id, board_id, archived=True, actor=agent)
        archived_by = get_board.execute(workspace_id, board_id).archived_by_agent_id
        update_board.execute(workspace_id, board_id, archived=False, actor=agent)

        assert archived_by == agent.id
        assert not _archived(workspace_id, board_id)

    @pytest.mark.parametrize("archived", [True, False])
    def test_an_agent_of_another_board_is_refused(self, archived: bool) -> None:
        workspace_id, board_id, other_id = _two_boards()
        if not archived:
            update_board.execute(workspace_id, board_id, archived=True, actor=a_person())
        stranger = Actor.agent(AgentFactory.create(board_id=other_id).id)

        with pytest.raises(ActingAgentOnAnotherBoard):
            update_board.execute(workspace_id, board_id, archived=archived, actor=stranger)

        assert _archived(workspace_id, board_id) is not archived

    def test_replay_of_an_archive_returns_the_first_result_and_changes_nothing(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        agent = AgentFactory.create(board_id=board_id)
        event = agent_event(agent.id, "evt-archive")
        first = update_board.execute(
            workspace_id, board_id, archived=True, actor=Actor.agent(agent.id), event=event
        )
        update_board.execute(workspace_id, board_id, archived=False, actor=a_person())

        replayed = update_board.execute(
            workspace_id, board_id, archived=True, actor=Actor.agent(agent.id), event=event
        )

        assert replayed == first == UpdatedBoard(board_id, "Sales", archived=True, changed=True)
        assert not _archived(workspace_id, board_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestFields:
    """K257: update_board(fields=[...]) sets the board's card fields, the
    whole list at once, as Board settings does."""

    DEADLINE = FieldInput(name="Deadline", type="date", on_card=True)
    SPEC = FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE, on_card=True)

    def test_sets_the_fields_and_answers_them(self) -> None:
        workspace_id, board_id, _ = _two_boards()

        result = update_board.execute(workspace_id, board_id, fields=[self.DEADLINE])

        assert result == UpdatedBoard(board_id, "Sales", changed=True, fields=(self.SPEC,))
        assert list_board_fields.execute(workspace_id, board_id) == (self.SPEC,)

    def test_idempotent_the_same_fields_again_is_changed_false(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        update_board.execute(workspace_id, board_id, fields=[self.DEADLINE])

        again = update_board.execute(workspace_id, board_id, fields=[self.DEADLINE])

        assert again == UpdatedBoard(board_id, "Sales", changed=False, fields=(self.SPEC,))

    def test_rename_and_fields_in_one_call(self) -> None:
        workspace_id, board_id, _ = _two_boards()

        result = update_board.execute(workspace_id, board_id, "Leads", fields=[self.DEADLINE])

        assert (result.name, result.fields, result.changed) == ("Leads", (self.SPEC,), True)

    def test_an_archived_board_takes_fields_only_with_its_unarchive(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        update_board.execute(workspace_id, board_id, archived=True)

        with pytest.raises(BoardArchived):
            update_board.execute(workspace_id, board_id, fields=[self.DEADLINE])
        restored = update_board.execute(
            workspace_id, board_id, archived=False, fields=[self.DEADLINE]
        )

        assert (restored.archived, restored.fields) == (False, (self.SPEC,))

    def test_replay_returns_the_first_fields_and_changes_nothing(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        event = agent_event(AgentFactory.create(board_id=board_id).id, "evt-fields")
        first = update_board.execute(workspace_id, board_id, fields=[self.DEADLINE], event=event)
        update_board.execute(workspace_id, board_id, fields=[])

        replayed = update_board.execute(workspace_id, board_id, fields=[self.DEADLINE], event=event)

        assert replayed == first == UpdatedBoard(board_id, "Sales", fields=(self.SPEC,))
        assert list_board_fields.execute(workspace_id, board_id) == ()


@pytest.mark.integration
@pytest.mark.django_db
class TestRotateWatchUrl:
    """K284.2: rotate_watch_url gives the board a new watch key, so the old
    public version URL stops answering (a leaked link)."""

    def test_a_new_key_replaces_the_old_one(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        old = get_watch_key.execute(workspace_id, board_id)

        result = update_board.execute(
            workspace_id, board_id, rotate_watch_url=True, actor=a_person()
        )

        new = get_watch_key.execute(workspace_id, board_id)
        assert result == UpdatedBoard(id=board_id, name="Sales", changed=True)
        assert (len(new), new != old) == (43, True)

    def test_a_board_without_a_key_gets_one(self) -> None:
        workspace_id, board_id, _ = _two_boards()

        update_board.execute(workspace_id, board_id, rotate_watch_url=True, actor=a_person())

        assert get_board.execute(workspace_id, board_id).watch_key is not None

    def test_every_call_rotates_again(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        keys = set()
        for _ in range(3):
            update_board.execute(workspace_id, board_id, rotate_watch_url=True)
            keys.add(get_watch_key.execute(workspace_id, board_id))

        assert len(keys) == 3

    def test_replay_returns_the_first_result_and_rotates_once(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        agent = Actor.agent(AgentFactory.create(board_id=board_id).id)
        event = agent_event(agent.id, "evt-rotate")
        first = update_board.execute(
            workspace_id, board_id, rotate_watch_url=True, actor=agent, event=event
        )
        after_first = get_watch_key.execute(workspace_id, board_id)

        replayed = update_board.execute(
            workspace_id, board_id, rotate_watch_url=True, actor=agent, event=event
        )

        assert replayed == first == UpdatedBoard(board_id, "Sales", changed=True)
        assert get_watch_key.execute(workspace_id, board_id) == after_first

    def test_an_archived_board_is_refused_and_keeps_its_key(self) -> None:
        workspace_id, board_id, _ = _two_boards()
        key = get_watch_key.execute(workspace_id, board_id)
        update_board.execute(workspace_id, board_id, archived=True, actor=a_person())

        with pytest.raises(BoardArchived):
            update_board.execute(workspace_id, board_id, rotate_watch_url=True, actor=a_person())

        assert get_board.execute(workspace_id, board_id).watch_key == key

    def test_an_agent_of_another_board_is_refused(self) -> None:
        workspace_id, board_id, other_id = _two_boards()
        key = get_watch_key.execute(workspace_id, board_id)
        stranger = Actor.agent(AgentFactory.create(board_id=other_id).id)

        with pytest.raises(ActingAgentOnAnotherBoard):
            update_board.execute(workspace_id, board_id, rotate_watch_url=True, actor=stranger)

        assert get_watch_key.execute(workspace_id, board_id) == key

    def test_false_alone_is_no_change(self) -> None:
        workspace_id, board_id, _ = _two_boards()

        with pytest.raises(BoardChangeRequired):
            update_board.execute(workspace_id, board_id, rotate_watch_url=False)
