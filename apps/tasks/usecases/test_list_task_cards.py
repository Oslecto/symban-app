from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pytest_django import DjangoAssertNumQueries

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound, ColumnNotFound
from apps.boards.usecases import create_board, list_columns
from apps.tasks._attachment_helpers import attach, board_agent, workspace_of
from apps.tasks._field_chip_helpers import DEADLINE, NOTES, PR_LINK, RISK, fill, with_fields
from apps.tasks._field_filter_helpers import field_board
from apps.tasks._recipient_helpers import directed_request
from apps.tasks._stalled_helpers import assigned_at, newest_entry_at, quiet_for, status_changed_at
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.cards import TaskCard, WaitingRequest, agent_assignee, person_assignee
from apps.tasks.domain.dependencies import Dependency
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import InvalidCursor
from apps.tasks.domain.field_filters import Condition
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.domain.subtasks import Progress
from apps.tasks.domain.tags import TagData
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import (
    add_comment,
    add_tag,
    archive_task,
    assign_task,
    create_tag,
    create_task,
    list_task_cards,
    list_tasks,
    remove_attachment,
    request_approval,
    set_agent_status,
    set_task_dependencies,
    unarchive_task,
    update_task,
)
from apps.workspaces.domain.people import build_person
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListTaskCards:
    def test_returns_each_task_with_its_assignees_in_assignment_order(self) -> None:
        workspace = WorkspaceFactory.create()
        ana = MembershipFactory.create(
            workspace=workspace, user=UserFactory.create(first_name="Ana", last_name="Example")
        ).user
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        # After the board: an agent belongs to one (K57.3).
        sdr = AgentFactory.create(workspace=workspace, name="SDR Agent", color="orange")
        todo, doing, _ = list_columns.execute(workspace.id, board.id)
        lead = create_task.execute(workspace.id, todo.id, TaskData(title="Lead"), actor=a_person())
        call = create_task.execute(workspace.id, doing.id, TaskData(title="Call"), actor=a_person())
        assign_task.execute(workspace.id, call.id, Actor.agent(sdr.id), actor=Actor.agent(sdr.id))
        assign_task.execute(workspace.id, call.id, Actor.person(ana.id), actor=Actor.person(ana.id))
        set_agent_status.execute(Actor.agent(sdr.id), call.id, AgentStatus.WORKING)

        cards = list_task_cards.execute(workspace.id, board.id)

        last = list_columns.execute(workspace.id, board.id)[-1]
        assert cards == [
            TaskCard(
                id=lead.id,
                key="S1",
                column_id=todo.id,
                title="Lead",
                done_column_id=last.id,
                done_column_name=last.name,
                last_activity_at=newest_entry_at(lead.id),
            ),
            TaskCard(
                id=call.id,
                key="S2",
                column_id=doing.id,
                title="Call",
                assignees=(
                    agent_assignee(
                        sdr.id,
                        "SDR Agent",
                        "orange",
                        AgentStatus.WORKING,
                        status_changed_at(call.id, sdr.id),
                    ),
                    person_assignee(build_person(ana.id, "Ana", "Example", ana.username)),
                ),
                done_column_id=last.id,
                done_column_name=last.name,
                last_activity_at=newest_entry_at(call.id),
            ),
        ]

    def test_a_waiting_task_carries_only_its_current_open_request(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        sdr = AgentFactory.create(board=board, name="SDR Agent")
        todo = list_columns.execute(workspace.id, board.id)[0]
        create_task.execute(workspace.id, todo.id, TaskData(title="Quiet"), actor=a_person())
        email = create_task.execute(
            workspace.id, todo.id, TaskData(title="Email"), actor=a_person()
        )
        agent = Actor.agent(sdr.id)
        request_approval.execute(agent, workspace.id, email.id, "Old?", None, "e1")
        new = request_approval.execute(agent, workspace.id, email.id, "Send it?", "Send", "e2")

        cards = list_task_cards.execute(workspace.id, board.id)

        assert [card.waiting for card in cards] == [
            None,
            WaitingRequest(
                id=new.pk,
                question="Send it?",
                action_label="Send",
                agent_id=sdr.id,
                agent_name="SDR Agent",
            ),
        ]

    def test_hides_another_workspace_board(self) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))

        with pytest.raises(BoardNotFound):
            list_task_cards.execute(WorkspaceFactory.create().id, theirs.id)

    def test_each_card_carries_its_labels_in_board_order(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Bugs"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        task = create_task.execute(workspace.id, todo.id, TaskData(title="Drag"), actor=a_person())
        actor = a_person()
        p1 = create_tag.execute(workspace.id, board.id, "P1", "orange", actor=actor)
        android = create_tag.execute(workspace.id, board.id, "Android", "green", actor=actor)
        add_tag.execute(workspace.id, task.id, android.id, actor=actor)
        add_tag.execute(workspace.id, task.id, p1.id, actor=actor)

        [card] = list_task_cards.execute(workspace.id, board.id)

        assert card.tags == (
            TagData(id=p1.id, name="P1", color="orange"),
            TagData(id=android.id, name="Android", color="green"),
        )

    def test_reads_the_whole_board_in_a_fixed_number_of_queries(
        self, django_assert_max_num_queries: DjangoAssertNumQueries
    ) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        for n in range(5):
            task = create_task.execute(
                workspace.id, todo.id, TaskData(title=f"T{n}"), actor=a_person()
            )
            agent = AgentFactory.create(workspace=workspace, color="green")
            assign_task.execute(
                workspace.id, task.id, Actor.agent(agent.id), actor=Actor.agent(agent.id)
            )
            set_agent_status.execute(Actor.agent(agent.id), task.id, AgentStatus.WORKING)
            person = MembershipFactory.create(workspace=workspace).user
            assign_task.execute(
                workspace.id, task.id, Actor.person(person.id), actor=Actor.person(person.id)
            )
            request_approval.execute(
                Actor.agent(agent.id), workspace.id, task.id, "Go?", None, f"e{n}"
            )

        # Board check, tasks, assignees, open requests, columns, subtasks
        # (K54), attachment counts (K85.3), tags (K158.2) and dependencies
        # (K212.3) and card field chips (K257.4): none per task. "working"
        # (K124) reads statuses and archiving already on the assignees.
        with django_assert_max_num_queries(10):
            cards = list_task_cards.execute(workspace.id, board.id)
            working = [c.working for c in cards]

        assert working == [True] * 5


@pytest.mark.integration
@pytest.mark.django_db
class TestFieldChips:
    """K257.4: the filled "on card" fields as chips, in field order."""

    def test_each_card_carries_the_chips_of_its_on_card_values(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        with_fields(workspace.id, board.id, RISK, NOTES, PR_LINK)
        filled = create_task.execute(workspace.id, todo.id, TaskData(title="A"), actor=a_person())
        empty = create_task.execute(workspace.id, todo.id, TaskData(title="B"), actor=a_person())
        fill(
            workspace.id,
            filled.id,
            {"pr_link": "https://github.com/o/r/pull/331", "notes": "Hidden", "risk": "High"},
        )

        cards = {c.id: c for c in list_task_cards.execute(workspace.id, board.id)}

        assert [(c.key, c.text) for c in cards[filled.id].chips] == [
            ("risk", "High"),
            ("pr_link", "PR #331"),
        ]
        assert cards[empty.id].chips == ()

    def test_a_date_is_measured_against_the_local_day_not_utc(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        with_fields(workspace.id, board.id, DEADLINE)
        task = create_task.execute(workspace.id, todo.id, TaskData(title="A"), actor=a_person())
        fill(workspace.id, task.id, {"deadline": "2026-11-20"})
        # 01:00 UTC on Nov 21 is still 22:00 on Nov 20 in São Paulo
        # (settings.TIME_ZONE): the deadline is today, not yesterday.
        late_evening = datetime(2026, 11, 21, 1, 0, tzinfo=UTC)
        monkeypatch.setattr(timezone, "now", lambda: late_evening)

        (card,) = list_task_cards.execute(workspace.id, board.id)

        assert [(c.tone, c.spoken) for c in card.chips] == [("soon", "Deadline due today, Nov 20")]

    def test_chips_add_one_query_for_the_whole_board(
        self, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        with_fields(workspace.id, board.id, DEADLINE, RISK)
        first = create_task.execute(workspace.id, todo.id, TaskData(title="A"), actor=a_person())
        fill(workspace.id, first.id, {"deadline": "2026-11-28", "risk": "Low"})
        with CaptureQueriesContext(connection) as few:
            list_task_cards.execute(workspace.id, board.id)
        for n in range(10):
            task = create_task.execute(
                workspace.id, todo.id, TaskData(title=f"T{n}"), actor=a_person()
            )
            fill(workspace.id, task.id, {"deadline": "2026-11-28", "risk": "High"})

        with django_assert_num_queries(len(few)):
            cards = list_task_cards.execute(workspace.id, board.id)

        assert sum(len(c.chips) for c in cards) == 22


@pytest.mark.integration
@pytest.mark.django_db
class TestSubtasks:
    def test_each_card_names_its_parent_and_a_parent_carries_its_subtasks(self) -> None:
        family = a_family()
        shipped = family.subtask("K54.1", family.done)
        waiting = family.subtask("K54.2", family.doing)
        filed = family.subtask("K54.3", family.done, archived=True)
        family.wait_on(waiting)

        cards = {
            card.id: card for card in list_task_cards.execute(family.workspace_id, family.board_id)
        }

        parent = cards[family.parent.pk]
        assert parent.parent_id is None
        assert [s.id for s in parent.subtasks] == [shipped.pk, waiting.pk, filed.pk]
        assert parent.progress == Progress(done=2, total=3, waiting=1)
        assert (cards[waiting.pk].parent_id, cards[waiting.pk].progress) == (family.parent.pk, None)
        assert filed.pk not in cards

    def test_subtasks_add_no_query_per_parent(
        self, django_assert_max_num_queries: DjangoAssertNumQueries
    ) -> None:
        family = a_family()
        second = TaskFactory.create(title="K55", column=family.todo)
        for parent in (family.parent, second):
            for _ in range(3):
                family.wait_on(TaskFactory.create(column=family.doing, parent=parent))
                TaskFactory.create(
                    column=family.done, parent=parent, archived_at=timezone.now(), position=None
                )

        # The same ten queries as a board without subtasks, whatever the
        # number of parents.
        with django_assert_max_num_queries(10):
            cards = list_task_cards.execute(family.workspace_id, family.board_id)

        progress = {c.id: c.progress for c in cards if c.progress is not None}
        assert progress == {
            family.parent.pk: Progress(done=3, total=6, waiting=3),
            second.pk: Progress(done=3, total=6, waiting=3),
        }

    def test_a_card_without_subtasks_has_no_progress(self) -> None:
        family = a_family()

        [card] = list_task_cards.execute(family.workspace_id, family.board_id)

        assert (card.parent_id, card.subtasks, card.progress) == (None, (), None)

    def test_cards_know_their_parents_title_and_whether_they_are_done(self) -> None:
        family = a_family()
        doing = family.subtask("K54.1", family.doing)
        shipped = family.subtask("K54.2", family.done)

        cards = {c.id: c for c in list_task_cards.execute(family.workspace_id, family.board_id)}

        assert (cards[doing.pk].parent_title, cards[doing.pk].done) == ("K54", False)
        assert (cards[shipped.pk].done, cards[shipped.pk].folded) == (True, True)
        parent = cards[family.parent.pk]
        assert [(s.id, s.column_position) for s in parent.subtasks] == [
            (doing.pk, family.doing.position),
            (shipped.pk, family.done.position),
        ]

    def test_an_archived_parent_still_names_its_active_subtask(self) -> None:
        family = a_family()
        doing = family.subtask("K54.1", family.doing)
        archive_task.execute(family.workspace_id, family.parent.pk, actor=a_person())
        unarchive_task.execute(family.workspace_id, doing.pk, actor=a_person())

        [card] = list_task_cards.execute(family.workspace_id, family.board_id)

        assert (card.id, card.parent_title) == (doing.pk, "K54")

    def test_each_card_knows_the_boards_last_column(self) -> None:
        family = a_family()

        [card] = list_task_cards.execute(family.workspace_id, family.board_id)

        assert (card.done_column_id, card.done_column_name) == (family.done.pk, "Pronto")


@pytest.mark.integration
@pytest.mark.django_db
class TestDependencies:
    """K212.3: each card carries what it depends on, for its chip."""

    def test_each_card_carries_its_dependencies_done_when_in_the_last_column(self) -> None:
        family = a_family()
        building = TaskFactory.create(title="Build", key="K230", column=family.doing)
        shipped = TaskFactory.create(title="Spec", key="K229", column=family.done)
        set_task_dependencies.execute(
            family.workspace_id, family.parent.pk, [building.pk, shipped.pk], actor=a_person()
        )

        cards = {c.id: c for c in list_task_cards.execute(family.workspace_id, family.board_id)}

        card = cards[family.parent.pk]
        assert card.depends_on == (
            Dependency(building.pk, "K230", "Build", family.doing.pk, "Doing", done=False),
            Dependency(shipped.pk, "K229", "Spec", family.done.pk, "Pronto", done=True),
        )
        assert card.blocked_by == ("K230",)
        assert cards[building.pk].depends_on == ()

    def test_dependencies_add_no_query_per_card(
        self, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        family = a_family()
        target = TaskFactory.create(column=family.doing)
        set_task_dependencies.execute(
            family.workspace_id, family.parent.pk, [target.pk], actor=a_person()
        )
        with CaptureQueriesContext(connection) as few:
            list_task_cards.execute(family.workspace_id, family.board_id)
        for _ in range(10):
            task = TaskFactory.create(column=family.todo)
            set_task_dependencies.execute(
                family.workspace_id, task.pk, [target.pk], actor=a_person()
            )

        with django_assert_num_queries(len(few)):
            cards = list_task_cards.execute(family.workspace_id, family.board_id)

        assert sum(1 for c in cards if c.blocked_by) == 11


@pytest.mark.integration
@pytest.mark.django_db
class TestLastActivity:
    """K70: each card's last activity, and whether its working agent looks stuck."""

    @staticmethod
    def working_task() -> tuple[int, int, int]:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Dev"))
        agent = Actor.agent(AgentFactory.create(board=board, name="Dev").id)
        todo = list_columns.execute(workspace.id, board.id)[0]
        task = create_task.execute(workspace.id, todo.id, TaskData(title="K62"), actor=a_person())
        assign_task.execute(workspace.id, task.id, agent, actor=agent)
        set_agent_status.execute(agent, task.id, AgentStatus.WORKING)
        return workspace.id, board.id, task.id

    def test_a_card_carries_its_newest_timeline_entry(self) -> None:
        workspace_id, board_id, task_id = self.working_task()

        [card] = list_task_cards.execute(workspace_id, board_id)

        assert card.last_activity_at == newest_entry_at(task_id)
        assert card.stalled is False

    def test_a_working_agent_on_a_task_quiet_for_over_30_min_is_stalled(self) -> None:
        workspace_id, board_id, task_id = self.working_task()
        quiet_since = quiet_for(task_id, timedelta(minutes=31))

        [card] = list_task_cards.execute(workspace_id, board_id)

        assert card.last_activity_at == quiet_since
        assert card.stalled is True
        assert card.stalled_label == "No activity for 31 min"
        assert [assignee.signal for assignee in card.assignees] == ["stalled"]

    @staticmethod
    def asked_task(*, by_agent: bool) -> tuple[int, int]:
        """A card with an agent on it whose newest entry, 3 h ago, is a
        comment by a person, or by that agent."""
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Dev"))
        agent = Actor.agent(AgentFactory.create(board=board, name="Dev").id)
        todo = list_columns.execute(workspace.id, board.id)[0]
        task = create_task.execute(workspace.id, todo.id, TaskData(title="K62"), actor=a_person())
        assign_task.execute(workspace.id, task.id, agent, actor=a_person())
        author = agent if by_agent else a_person()
        add_comment.execute(workspace.id, task.id, "News?", actor=author)
        quiet_for(task.id, timedelta(hours=3))
        return workspace.id, board.id

    def test_a_card_a_person_spoke_on_last_over_2_hours_ago_waits_for_its_agent(
        self,
    ) -> None:
        # K346: its "No agent reply for ..." badge.
        [card] = list_task_cards.execute(*self.asked_task(by_agent=False))

        assert card.stalled is False
        assert card.unanswered is not None and card.unanswered >= timedelta(hours=3)
        assert card.badge_label == "No agent reply for 3 h"

    def test_a_card_its_agent_answered_last_does_not_wait(self) -> None:
        [card] = list_task_cards.execute(*self.asked_task(by_agent=True))

        assert (card.unanswered, card.badge_label) == (None, "")

    def test_quiet_for_29_min_is_not_stalled(self) -> None:
        workspace_id, board_id, task_id = self.working_task()
        quiet_for(task_id, timedelta(minutes=29))

        [card] = list_task_cards.execute(workspace_id, board_id)

        assert (card.stalled, [a.signal for a in card.assignees]) == (False, ["working"])

    def test_an_agent_carries_when_its_status_last_changed(self) -> None:
        workspace_id, board_id, task_id = self.working_task()
        [row] = list_task_cards.execute(workspace_id, board_id)[0].assignees

        assert row.status_since == status_changed_at(task_id, row.actor.id)
        assert row.status_since is not None

    def test_an_agent_whose_status_never_changed_reads_its_assignment(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Dev"))
        agent = Actor.agent(AgentFactory.create(board=board).id)
        person = Actor.person(MembershipFactory.create(workspace=workspace).user_id)
        todo = list_columns.execute(workspace.id, board.id)[0]
        task = create_task.execute(workspace.id, todo.id, TaskData(title="K62"), actor=person)
        assign_task.execute(workspace.id, task.id, agent, actor=agent)
        assign_task.execute(workspace.id, task.id, person, actor=person)

        [card] = list_task_cards.execute(workspace.id, board.id)

        since = [assignee.status_since for assignee in card.assignees]
        assert since == [assigned_at(task.id, agent.id), None]


@pytest.mark.integration
@pytest.mark.django_db
class TestAttachmentCount:
    def test_each_card_counts_its_attachments_without_the_removed(self) -> None:
        task = TaskFactory.create()
        other = TaskFactory.create(column=task.column)
        coder = board_agent(task)
        attach(task, "a.png", actor=coder)
        gone = attach(task, "b.png", actor=coder)
        attach(task, "c.txt", b"hi", actor=coder)
        remove_attachment.execute(workspace_of(task), gone.id, actor=coder)

        cards = list_task_cards.execute(workspace_of(task), task.column.board_id)

        counts = {card.id: card.attachment_count for card in cards}
        assert (counts[task.id], counts[other.id]) == (2, 0)


def _three_cards_in_two_columns() -> tuple[int, int, int, list[int]]:
    """A board whose To do holds tasks b, a (board order) and Doing holds c,
    created a, b, c so ids and board order differ. Returns workspace, board,
    To do's id and the ids [a, b, c]."""
    workspace = WorkspaceFactory.create()
    board = create_board.execute(workspace.id, BoardData(name="Sales"))
    todo, doing, _done = list_columns.execute(workspace.id, board.id)
    a = TaskFactory.create(column=todo, position=1)
    b = TaskFactory.create(column=todo, position=0)
    c = TaskFactory.create(column=doing, position=0)
    return workspace.id, board.id, todo.pk, [a.pk, b.pk, c.pk]


@pytest.mark.integration
@pytest.mark.django_db
class TestPage:
    def test_without_column_limit_or_cursor_is_every_card_in_board_order(self) -> None:
        workspace_id, board_id, _todo, (a, b, c) = _three_cards_in_two_columns()

        page = list_task_cards.page(workspace_id, board_id)

        assert ([card.id for card in page.tasks], page.next_cursor) == ([b, a, c], None)

    def test_column_id_keeps_only_that_columns_cards(self) -> None:
        workspace_id, board_id, todo, (a, b, _c) = _three_cards_in_two_columns()

        page = list_task_cards.page(workspace_id, board_id, todo)

        assert ([card.id for card in page.tasks], page.next_cursor) == ([b, a], None)

    def test_refuses_a_column_of_another_board(self) -> None:
        workspace_id, board_id, _todo, _ids = _three_cards_in_two_columns()
        other = create_board.execute(workspace_id, BoardData(name="Other"))
        theirs = list_columns.execute(workspace_id, other.id)[0]

        with pytest.raises(ColumnNotFound):
            list_task_cards.page(workspace_id, board_id, theirs.pk)

    def test_pages_by_task_id_and_keeps_board_order_within_a_page(self) -> None:
        workspace_id, board_id, _todo, (a, b, c) = _three_cards_in_two_columns()

        first = list_task_cards.page(workspace_id, board_id, limit=2)
        assert first.next_cursor is not None
        second = list_task_cards.page(workspace_id, board_id, limit=2, cursor=first.next_cursor)

        assert [card.id for card in first.tasks] == [b, a]
        assert ([card.id for card in second.tasks], second.next_cursor) == ([c], None)

    def test_a_cursor_alone_reads_a_default_size_page(self) -> None:
        workspace_id, board_id, _todo, (_a, b, c) = _three_cards_in_two_columns()
        first = list_task_cards.page(workspace_id, board_id, limit=1)
        assert first.next_cursor is not None

        rest = list_task_cards.page(workspace_id, board_id, cursor=first.next_cursor)

        assert ([card.id for card in rest.tasks], rest.next_cursor) == ([b, c], None)

    def test_q_keeps_the_cards_the_board_search_finds(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        todo, doing, _done = list_columns.execute(workspace.id, board.id)
        acao = TaskFactory.create(column=todo, key="S1", title="Revisar ação")
        TaskFactory.create(column=todo, key="S2", title="Deploy")
        login = TaskFactory.create(column=doing, key="S13", title="Login")

        by_title = list_task_cards.page(workspace.id, board.id, q="ACAO")
        by_key = list_task_cards.page(workspace.id, board.id, q="s13")

        assert [card.id for card in by_title.tasks] == [acao.pk]
        assert [card.id for card in by_key.tasks] == [login.pk]

    def test_refuses_a_cursor_handed_out_for_another_column_or_compact(self) -> None:
        workspace_id, board_id, todo, _ids = _three_cards_in_two_columns()
        cursor = list_task_cards.page(workspace_id, board_id, limit=1).next_cursor
        assert cursor is not None

        with pytest.raises(InvalidCursor):
            list_task_cards.page(workspace_id, board_id, todo, cursor=cursor)
        with pytest.raises(InvalidCursor):
            list_task_cards.page(workspace_id, board_id, compact=True, cursor=cursor)


@pytest.mark.integration
@pytest.mark.django_db
class TestFieldFilterFromQuery:
    """K276.2: the board page's `f.` query, through the same rule as list_tasks."""

    def test_the_url_filter_leaves_the_same_tasks_as_list_tasks(self) -> None:
        board = field_board()
        query = {"f.risk.in": ["high", "Low"], "f.estimate.min": ["10"], "f.old": ["set"]}

        loaded = list_task_cards.with_labels(board.workspace_id, board.board_id, query)
        agent = list_tasks.execute(
            board.workspace_id,
            board.board_id,
            field_filter={"risk": {"in": ["high", "Low"]}, "estimate": {"min": "10"}},
        )

        assert [spec.key for spec in loaded.fields] == ["risk", "estimate", "due", "pr"]
        assert [(f.spec.key, f.condition) for f in loaded.field_filters] == [
            ("risk", Condition.ANY_OF),
            ("estimate", Condition.RANGE),
        ]
        assert loaded.field_match is not None
        passing = [card.id for card in loaded.cards if loaded.field_match.passes(card.id)]
        assert passing == [task.id for task in agent] == [board.high]

    def test_is_empty_passes_the_tasks_with_no_value(self) -> None:
        board = field_board()

        loaded = list_task_cards.with_labels(
            board.workspace_id, board.board_id, {"f.pr": ["empty"]}
        )

        assert loaded.field_match is not None
        passing = [card.id for card in loaded.cards if loaded.field_match.passes(card.id)]
        assert passing == [board.low, board.blank, board.archived_field]

    def test_without_a_filter_nothing_is_narrowed(self) -> None:
        board = field_board()

        loaded = list_task_cards.with_labels(board.workspace_id, board.board_id)

        assert loaded.field_filters == ()
        assert loaded.field_match is None
        assert len(loaded.fields) == 4

    def test_a_filter_costs_one_query_whatever_the_board_size(self) -> None:
        board = field_board()
        query = {"f.risk": ["set"]}
        with CaptureQueriesContext(connection) as plain:
            list_task_cards.with_labels(board.workspace_id, board.board_id)
        with CaptureQueriesContext(connection) as few:
            list_task_cards.with_labels(board.workspace_id, board.board_id, query)
        person = a_person()
        for n in range(20):
            task = create_task.execute(
                board.workspace_id, board.column_ids[0], TaskData(title=f"M{n}"), actor=person
            )
            update_task.execute(
                board.workspace_id, task.id, TaskEdit(fields={"risk": "Low"}), actor=person
            )
        with CaptureQueriesContext(connection) as many:
            loaded = list_task_cards.with_labels(board.workspace_id, board.board_id, query)

        assert len(few) == len(plain) + 1 == len(many)
        assert loaded.field_match is not None
        assert sum(loaded.field_match.passes(card.id) for card in loaded.cards) == 22


@pytest.mark.integration
@pytest.mark.django_db
def test_a_waiting_card_names_the_person_asked() -> None:
    directed = directed_request()

    (card,) = list_task_cards.execute(directed.workspace_id, directed.board_id)

    assert card.waiting is not None
    assert card.waiting.to == directed.person
