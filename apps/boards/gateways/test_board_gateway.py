import threading
from typing import TYPE_CHECKING

import pytest
from django.db import DataError, IntegrityError, connections, transaction

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.exceptions import (
    ArchivedBoardHasName,
    BoardNameAlreadyTaken,
    BoardNotFound,
)
from apps.boards.factories import BoardFactory
from apps.boards.gateways import board_gateway
from apps.boards.models import Board
from apps.workspaces.factories import WorkspaceFactory, a_person

if TYPE_CHECKING:
    from apps.workspaces.models import Workspace


@pytest.fixture
def workspace(db: None) -> "Workspace":
    return WorkspaceFactory.create()


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateBoard:
    def test_persists_the_row_in_the_workspace(self, workspace: "Workspace") -> None:
        board = board_gateway.create_board(workspace.id, "Backlog", "B")

        persisted = Board.objects.get(pk=board.pk)
        assert (persisted.workspace_id, persisted.name) == (workspace.id, "Backlog")

    def test_translates_duplicate_into_domain_exception(self, workspace: "Workspace") -> None:
        board_gateway.create_board(workspace.id, "Backlog", "B")

        with pytest.raises(BoardNameAlreadyTaken, match="already exists in this workspace"):
            board_gateway.create_board(workspace.id, "Backlog", "B")

    def test_treats_names_differing_only_by_case_as_duplicates(
        self, workspace: "Workspace"
    ) -> None:
        board_gateway.create_board(workspace.id, "Backlog", "B")

        with pytest.raises(BoardNameAlreadyTaken):
            board_gateway.create_board(workspace.id, "backlog", "B")

        assert list(Board.objects.values_list("name", flat=True)) == ["Backlog"]

    def test_allows_the_same_name_in_another_workspace(self, workspace: "Workspace") -> None:
        other = WorkspaceFactory.create()
        board_gateway.create_board(workspace.id, "Backlog", "B")

        board_gateway.create_board(other.id, "Backlog", "B")

        assert Board.objects.filter(name="Backlog").count() == 2

    def test_keeps_the_outer_transaction_usable_after_a_duplicate(
        self, workspace: "Workspace"
    ) -> None:
        # A use case wraps gateway calls in `transaction.atomic()`. Without the
        # savepoint inside the gateway, the failed INSERT would poison the
        # outer transaction and the next query would raise.
        with transaction.atomic():
            board_gateway.create_board(workspace.id, "Backlog", "B")
            with pytest.raises(BoardNameAlreadyTaken):
                board_gateway.create_board(workspace.id, "Backlog", "B")
            board_gateway.create_board(workspace.id, "Done", "B")

        assert sorted(Board.objects.values_list("name", flat=True)) == ["Backlog", "Done"]


@pytest.mark.integration
@pytest.mark.django_db
class TestListBoards:
    def test_returns_only_the_boards_of_the_workspace_by_name(self, workspace: "Workspace") -> None:
        board_gateway.create_board(workspace.id, "Sales", "B")
        board_gateway.create_board(workspace.id, "Dev", "B")
        board_gateway.create_board(WorkspaceFactory.create().id, "Marketing", "B")

        boards = board_gateway.list_boards(workspace.id)

        assert [board.name for board in boards] == ["Dev", "Sales"]

    def test_filters_by_a_case_insensitive_substring(self, workspace: "Workspace") -> None:
        board_gateway.create_board(workspace.id, "Sales", "B")
        board_gateway.create_board(workspace.id, "Dev", "B")

        boards = board_gateway.list_boards(workspace.id, name_contains="aL")

        assert [board.name for board in boards] == ["Sales"]

    def test_lists_active_boards_unless_asked_for_the_archived(
        self, workspace: "Workspace"
    ) -> None:
        board_gateway.create_board(workspace.id, "Sales", "B")
        old = board_gateway.create_board(workspace.id, "Old", "B")
        board_gateway.set_archived(old.id, a_person())

        active = board_gateway.list_boards(workspace.id)
        archived = board_gateway.list_boards(workspace.id, archived=True)

        assert ([b.name for b in active], [b.name for b in archived]) == (["Sales"], ["Old"])


@pytest.mark.integration
@pytest.mark.django_db
class TestListEveryBoard:
    def test_lists_active_and_archived_boards_within_by_name(self, workspace: "Workspace") -> None:
        sales = board_gateway.create_board(workspace.id, "Sales", "B")
        old = board_gateway.create_board(workspace.id, "Old", "B")
        board_gateway.set_archived(old.id, a_person())
        hidden = board_gateway.create_board(workspace.id, "Hidden", "B")
        theirs = board_gateway.create_board(WorkspaceFactory.create().id, "Theirs", "B")

        boards = board_gateway.list_every_board(workspace.id, {sales.id, old.id, theirs.id})

        assert [board.name for board in boards] == ["Old", "Sales"]
        assert hidden.id not in {board.id for board in boards}


@pytest.mark.integration
@pytest.mark.django_db
class TestGetBoard:
    def test_returns_the_board_when_it_belongs_to_the_workspace(
        self, workspace: "Workspace"
    ) -> None:
        created = board_gateway.create_board(workspace.id, "Sales", "B")

        assert board_gateway.get_board(workspace.id, created.id) == created

    def test_translates_a_board_of_another_workspace_into_not_found(
        self, workspace: "Workspace"
    ) -> None:
        theirs = board_gateway.create_board(WorkspaceFactory.create().id, "Secret", "B")

        with pytest.raises(BoardNotFound, match=str(theirs.id)):
            board_gateway.get_board(workspace.id, theirs.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestRenameBoard:
    def test_writes_the_new_name(self, workspace: "Workspace") -> None:
        board = board_gateway.create_board(workspace.id, "Sales", "B")

        board_gateway.rename_board(board.id, "Inside sales")

        assert Board.objects.get(pk=board.pk).name == "Inside sales"

    def test_translates_a_taken_name_and_keeps_the_outer_transaction_usable(
        self, workspace: "Workspace"
    ) -> None:
        board_gateway.create_board(workspace.id, "Dev", "B")
        board = board_gateway.create_board(workspace.id, "Sales", "B")

        with transaction.atomic():
            with pytest.raises(BoardNameAlreadyTaken):
                board_gateway.rename_board(board.id, "dev")
            board_gateway.rename_board(board.id, "Ops")

        assert sorted(Board.objects.values_list("name", flat=True)) == ["Dev", "Ops"]


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedBoardKeepsItsName:
    """K157, item 15: the name stays reserved while the board is archived,
    and the refusal says so."""

    def test_create_with_an_archived_boards_name_says_so(self, workspace: "Workspace") -> None:
        old = board_gateway.create_board(workspace.id, "Old", "B")
        board_gateway.set_archived(old.id, a_person())

        with pytest.raises(ArchivedBoardHasName, match="An archived board already has this name"):
            board_gateway.create_board(workspace.id, "OLD", "B")

    def test_rename_to_an_archived_boards_name_says_so(self, workspace: "Workspace") -> None:
        old = board_gateway.create_board(workspace.id, "Old", "B")
        board_gateway.set_archived(old.id, a_person())
        board = board_gateway.create_board(workspace.id, "Sales", "B")

        with pytest.raises(ArchivedBoardHasName, match="An archived board already has this name"):
            board_gateway.rename_board(board.id, "old")

    def test_an_active_boards_name_keeps_the_usual_message(self, workspace: "Workspace") -> None:
        board_gateway.create_board(workspace.id, "Dev", "B")

        with pytest.raises(BoardNameAlreadyTaken) as raised:
            board_gateway.create_board(workspace.id, "Dev", "B")

        assert not isinstance(raised.value, ArchivedBoardHasName)


@pytest.mark.integration
@pytest.mark.django_db
class TestLockActiveBoards:
    def test_returns_the_active_boards_of_the_workspace_by_id(self, workspace: "Workspace") -> None:
        first = board_gateway.create_board(workspace.id, "Sales", "B")
        second = board_gateway.create_board(workspace.id, "Dev", "B")
        old = board_gateway.create_board(workspace.id, "Old", "B")
        board_gateway.set_archived(old.id, a_person())
        board_gateway.create_board(WorkspaceFactory.create().id, "Theirs", "B")

        with transaction.atomic():
            assert board_gateway.lock_active_boards(workspace.id) == [first.id, second.id]


@pytest.mark.integration
@pytest.mark.django_db
class TestRevision:
    def test_starts_at_0_and_counts_each_bump(self, workspace: "Workspace") -> None:
        board = board_gateway.create_board(workspace.id, "Backlog", "B")

        bumps = [board_gateway.bump_revision(board.id) for _ in range(2)]

        assert (board.revision, bumps) == (0, [1, 2])
        assert Board.objects.get(pk=board.pk).revision == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestLockBoard:
    def test_returns_the_board_of_the_workspace(self, workspace: "Workspace") -> None:
        board = board_gateway.create_board(workspace.id, "Backlog", "B")

        with transaction.atomic():
            assert board_gateway.lock_board(workspace.id, board.id) == board

    def test_another_workspaces_board_is_not_found(self, workspace: "Workspace") -> None:
        board = board_gateway.create_board(WorkspaceFactory.create().id, "Backlog", "B")

        with pytest.raises(BoardNotFound), transaction.atomic():
            board_gateway.lock_board(workspace.id, board.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestTakeTaskNumber:
    def test_gives_the_prefix_and_counts_up_from_one(self) -> None:
        board = board_gateway.create_board(WorkspaceFactory.create().id, "Kanban IA", "K")

        taken = [board_gateway.take_task_number(board.id) for _ in range(3)]

        assert taken == [("K", 1), ("K", 2), ("K", 3)]

    def test_a_prefix_must_be_one_to_five_capital_letters(self) -> None:
        workspace_id = WorkspaceFactory.create().id

        for prefix in ("", "k", "ABCDEF", "K1"):
            # Six letters overflow the column before the check runs.
            with pytest.raises((IntegrityError, DataError)), transaction.atomic():
                Board.objects.create(workspace_id=workspace_id, name=prefix, key_prefix=prefix)


# transaction=True: each thread commits on its own connection.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestTakeTaskNumberConcurrency:
    def test_a_concurrent_take_waits_and_gets_the_next_number(self) -> None:
        board = board_gateway.create_board(WorkspaceFactory.create().id, "Kanban IA", "K")
        taken: dict[str, tuple[str, int]] = {}
        first_took, release = threading.Event(), threading.Event()

        def take(name: str, hold: bool) -> None:
            try:
                with transaction.atomic():
                    taken[name] = board_gateway.take_task_number(board.id)
                    if hold:
                        first_took.set()
                        release.wait(timeout=10)
            finally:
                connections.close_all()

        first = threading.Thread(target=take, args=("first", True))
        first.start()
        assert first_took.wait(timeout=10)
        second = threading.Thread(target=take, args=("second", False))
        second.start()
        second.join(timeout=0.5)
        waited = second.is_alive()
        release.set()
        first.join(timeout=10)
        second.join(timeout=10)

        assert waited, "the second take should wait for the first transaction"
        assert taken == {"first": ("K", 1), "second": ("K", 2)}


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiving:
    """K157.3: the archived state, set and cleared by compare-and-set so a
    replayed archive or restore changes nothing."""

    def test_set_archived_stamps_the_time_and_the_person(self, workspace: "Workspace") -> None:
        board = BoardFactory.create(workspace=workspace)
        person = a_person()

        assert board_gateway.set_archived(board.pk, person) is True

        board.refresh_from_db()
        assert board.archived_at is not None
        assert (board.archived_by_person_id, board.archived_by_agent_id) == (person.id, None)

    def test_set_archived_by_an_agent_records_the_agent(self, workspace: "Workspace") -> None:
        board = BoardFactory.create(workspace=workspace)
        agent = AgentFactory.create(workspace=workspace, board=board)

        board_gateway.set_archived(board.pk, Actor.agent(agent.pk))

        board.refresh_from_db()
        assert (board.archived_by_person_id, board.archived_by_agent_id) == (None, agent.pk)

    def test_idempotent_set_archived_twice_keeps_the_first_stamp(
        self, workspace: "Workspace"
    ) -> None:
        board = BoardFactory.create(workspace=workspace)
        first, second = a_person(), a_person()
        board_gateway.set_archived(board.pk, first)
        stamped = Board.objects.get(pk=board.pk).archived_at

        assert board_gateway.set_archived(board.pk, second) is False

        board.refresh_from_db()
        assert (board.archived_at, board.archived_by_person_id) == (stamped, first.id)

    def test_clear_archived_restores_an_active_board(self, workspace: "Workspace") -> None:
        board = BoardFactory.create(workspace=workspace)
        board_gateway.set_archived(board.pk, a_person())

        assert board_gateway.clear_archived(board.pk) is True

        board.refresh_from_db()
        assert (board.archived_at, board.archived_by_person_id) == (None, None)

    def test_idempotent_clear_archived_on_an_active_board_is_false(
        self, workspace: "Workspace"
    ) -> None:
        board = BoardFactory.create(workspace=workspace)

        assert board_gateway.clear_archived(board.pk) is False
        assert Board.objects.get(pk=board.pk).archived_at is None

    def test_is_archived_reads_the_state(self, workspace: "Workspace") -> None:
        active, archived = BoardFactory.create_batch(2, workspace=workspace)
        board_gateway.set_archived(archived.pk, a_person())

        assert (board_gateway.is_archived(active.pk), board_gateway.is_archived(archived.pk)) == (
            False,
            True,
        )

    def test_an_archiver_without_the_time_is_refused_by_the_database(
        self, workspace: "Workspace"
    ) -> None:
        board = BoardFactory.create(workspace=workspace)

        with pytest.raises(IntegrityError, match="board_archiver_only_while_archived"):
            Board.objects.filter(pk=board.pk).update(archived_by_person_id=a_person().id)


@pytest.mark.integration
@pytest.mark.django_db
class TestWatchKey:
    def test_ensure_creates_a_random_43_character_key(self, workspace: "Workspace") -> None:
        board = BoardFactory.create(workspace=workspace)

        key = board_gateway.ensure_watch_key(board.pk)

        assert len(key) == 43
        assert Board.objects.get(pk=board.pk).watch_key == key
        other = board_gateway.ensure_watch_key(BoardFactory.create(workspace=workspace).pk)
        assert other != key

    def test_idempotent_ensure_twice_keeps_the_first_key(self, workspace: "Workspace") -> None:
        board = BoardFactory.create(workspace=workspace)

        first = board_gateway.ensure_watch_key(board.pk)
        second = board_gateway.ensure_watch_key(board.pk)

        assert second == first
        assert Board.objects.get(pk=board.pk).watch_key == first

    def test_rotate_replaces_the_key_it_was_given(self, workspace: "Workspace") -> None:
        board = BoardFactory.create(workspace=workspace)
        old = board_gateway.ensure_watch_key(board.pk)

        rotated = board_gateway.rotate_watch_key(board.pk, old)

        new = Board.objects.get(pk=board.pk).watch_key
        assert (rotated, len(new or ""), new != old) == (True, 43, True)

    def test_rotate_makes_a_key_for_a_board_without_one(self, workspace: "Workspace") -> None:
        board = BoardFactory.create(workspace=workspace)

        assert board_gateway.rotate_watch_key(board.pk, None) is True
        assert len(Board.objects.get(pk=board.pk).watch_key or "") == 43

    def test_rotate_compare_and_set_loses_to_a_key_changed_meanwhile(
        self, workspace: "Workspace"
    ) -> None:
        board = BoardFactory.create(workspace=workspace)
        old = board_gateway.ensure_watch_key(board.pk)
        board_gateway.rotate_watch_key(board.pk, old)
        current = Board.objects.get(pk=board.pk).watch_key

        assert board_gateway.rotate_watch_key(board.pk, old) is False
        assert Board.objects.get(pk=board.pk).watch_key == current

    def test_watched_board_reads_any_workspace_board(self, workspace: "Workspace") -> None:
        board = BoardFactory.create(workspace=workspace)
        key = board_gateway.ensure_watch_key(board.pk)

        found = board_gateway.watched_board(board.pk)

        assert found is not None
        assert (found.workspace_id, found.watch_key, found.archived_at) == (workspace.id, key, None)

    def test_watched_board_is_none_for_a_missing_board(self, db: None) -> None:
        assert board_gateway.watched_board(999_999) is None
