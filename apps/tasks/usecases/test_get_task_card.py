from datetime import timedelta

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.factories import ColumnFactory
from apps.boards.usecases import create_board, list_columns
from apps.tasks._attachment_helpers import attach, workspace_of
from apps.tasks._field_chip_helpers import NOTES, PR_LINK, RISK, fill, with_fields
from apps.tasks._recipient_helpers import directed_request, leave_board
from apps.tasks._stalled_helpers import assigned_at, newest_entry_at, quiet_for
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.cards import TaskCard, WaitingRequest, agent_assignee
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.domain.subtasks import Progress
from apps.tasks.domain.tags import TagData
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import (
    add_tag,
    archive_task,
    assign_task,
    create_tag,
    create_task,
    get_task_card,
    request_approval,
    set_agent_status,
    set_task_dependencies,
    unarchive_task,
)
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestGetTaskCard:
    def test_carries_the_chips_of_its_on_card_values(self) -> None:
        # K257.4: the card re-rendered alone (htmx) keeps its chips.
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        with_fields(workspace_id, column.board_id, RISK, NOTES, PR_LINK)
        task = create_task.execute(workspace_id, column.id, TaskData(title="A"), actor=a_person())
        other = create_task.execute(workspace_id, column.id, TaskData(title="B"), actor=a_person())
        fill(workspace_id, task.id, {"pr_link": "https://example.com/x", "notes": "Hidden"})
        fill(workspace_id, other.id, {"risk": "High"})

        card = get_task_card.execute(workspace_id, task.id)

        assert [(c.key, c.text) for c in card.chips] == [("pr_link", "example.com")]

    def test_returns_the_task_with_its_assignees(self) -> None:
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        task = create_task.execute(
            workspace_id, column.id, TaskData(title="Call"), actor=a_person()
        )
        create_task.execute(workspace_id, column.id, TaskData(title="Other"), actor=a_person())
        agent = AgentFactory.create(workspace_id=workspace_id, name="SDR", color="blue")
        assign_task.execute(
            workspace_id, task.id, Actor.agent(agent.id), actor=Actor.agent(agent.id)
        )

        card = get_task_card.execute(workspace_id, task.id)

        assert card == TaskCard(
            id=task.id,
            key=task.key,
            column_id=column.id,
            title="Call",
            assignees=(
                agent_assignee(
                    agent.id, "SDR", "blue", AgentStatus.NONE, assigned_at(task.id, agent.id)
                ),
            ),
            # The board's only column is its last one.
            done=True,
            done_column_id=column.id,
            done_column_name=column.name,
            last_activity_at=newest_entry_at(task.id),
        )

    def test_a_working_agent_on_a_quiet_task_is_stalled(self) -> None:
        # K70: the card swapped in after a change matches the board's.
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        task = create_task.execute(workspace_id, column.id, TaskData(title="K62"), actor=a_person())
        agent = Actor.agent(AgentFactory.create(board=column.board).id)
        assign_task.execute(workspace_id, task.id, agent, actor=agent)
        set_agent_status.execute(agent, task.id, AgentStatus.WORKING)
        quiet_since = quiet_for(task.id, timedelta(minutes=45))

        card = get_task_card.execute(workspace_id, task.id)

        assert (card.last_activity_at, card.stalled_label) == (
            quiet_since,
            "No activity for 45 min",
        )
        assert [assignee.signal for assignee in card.assignees] == ["stalled"]

    def test_a_card_a_person_spoke_on_last_over_2_hours_ago_waits_for_its_agent(
        self,
    ) -> None:
        # K346: the card swapped in after a change wears the board's badge.
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Dev"))
        todo = list_columns.execute(workspace_id, board.id)[0]
        task = create_task.execute(workspace_id, todo.id, TaskData(title="K62"), actor=a_person())
        agent = Actor.agent(AgentFactory.create(board=board).id)
        assign_task.execute(workspace_id, task.id, agent, actor=a_person())
        quiet_for(task.id, timedelta(hours=2, minutes=40))

        card = get_task_card.execute(workspace_id, task.id)

        assert card.badge_label == "No agent reply for 2 h 40 min"

    def test_a_task_with_no_timeline_entry_does_not_wait(self) -> None:
        task = TaskFactory.create()

        card = get_task_card.execute(task.column.board.workspace_id, task.id)

        assert (card.last_activity_at, card.unanswered) == (None, None)

    def test_a_task_without_an_open_request_is_not_waiting(self) -> None:
        column = ColumnFactory.create()
        task = create_task.execute(
            column.board.workspace_id, column.id, TaskData(title="Call"), actor=a_person()
        )

        assert get_task_card.execute(column.board.workspace_id, task.id).waiting is None

    def test_carries_the_current_open_request_after_a_supersede(self) -> None:
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        task = create_task.execute(
            workspace_id, column.id, TaskData(title="Email"), actor=a_person()
        )
        sdr = Actor.agent(AgentFactory.create(workspace_id=workspace_id, name="SDR").id)
        request_approval.execute(sdr, workspace_id, task.id, "Old?", None, "e1")
        new = request_approval.execute(sdr, workspace_id, task.id, "New?", None, "e2")

        card = get_task_card.execute(workspace_id, task.id)

        assert card.waiting == WaitingRequest(
            id=new.pk, question="New?", action_label="Approve", agent_id=sdr.id, agent_name="SDR"
        )

    def test_hides_a_task_of_another_workspace(self) -> None:
        column = ColumnFactory.create()
        task = create_task.execute(
            column.board.workspace_id, column.id, TaskData(title="Secret"), actor=a_person()
        )

        with pytest.raises(TaskNotFound):
            get_task_card.execute(WorkspaceFactory.create().id, task.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestSubtasks:
    def test_a_parent_card_carries_its_subtasks_and_a_subtask_its_parent(self) -> None:
        family = a_family()
        child = family.subtask("K54.1", family.done)

        parent_card = get_task_card.execute(family.workspace_id, family.parent.pk)
        child_card = get_task_card.execute(family.workspace_id, child.pk)

        assert parent_card.progress == Progress(done=1, total=1, waiting=0)
        assert [s.id for s in parent_card.subtasks] == [child.pk]
        assert (child_card.parent_id, child_card.subtasks) == (family.parent.pk, ())

    def test_a_card_knows_its_parents_title_and_whether_it_is_done(self) -> None:
        family = a_family()
        child = family.subtask("K54.1", family.done)

        card = get_task_card.execute(family.workspace_id, child.pk)

        assert (card.parent_title, card.done, card.folded) == ("K54", True, True)
        assert get_task_card.execute(family.workspace_id, family.parent.pk).done is False

    def test_carries_what_it_depends_on(self) -> None:
        family = a_family()
        building = TaskFactory.create(title="Build", key="K230", column=family.doing)
        set_task_dependencies.execute(
            family.workspace_id, family.parent.pk, [building.pk], actor=a_person()
        )

        card = get_task_card.execute(family.workspace_id, family.parent.pk)

        assert [(d.key, d.done) for d in card.depends_on] == [("K230", False)]
        assert card.blocked_by == ("K230",)

    def test_a_done_subtask_of_an_archived_parent_is_not_folded(self) -> None:
        family = a_family()
        child = family.subtask("K54.1", family.done)
        archive_task.execute(family.workspace_id, family.parent.pk, actor=a_person())
        unarchive_task.execute(family.workspace_id, child.pk, actor=a_person())

        card = get_task_card.execute(family.workspace_id, child.pk)

        assert (card.done, card.parent_on_board, card.folded) == (True, False, False)

    def test_carries_the_tasks_labels_in_board_order(self) -> None:
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        task = create_task.execute(
            workspace_id, column.id, TaskData(title="Drag"), actor=a_person()
        )
        actor = a_person()
        p1 = create_tag.execute(workspace_id, column.board_id, "P1", "orange", actor=actor)
        android = create_tag.execute(workspace_id, column.board_id, "Android", "green", actor=actor)
        add_tag.execute(workspace_id, task.id, android.id, actor=actor)
        add_tag.execute(workspace_id, task.id, p1.id, actor=actor)

        card = get_task_card.execute(workspace_id, task.id)

        assert card.tags == (
            TagData(id=p1.id, name="P1", color="orange"),
            TagData(id=android.id, name="Android", color="green"),
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestGetTaskCardAttachments:
    def test_counts_the_tasks_attachments(self) -> None:
        task = TaskFactory.create()
        attach(task, "a.png")
        attach(task, "b.log", b"x")

        card = get_task_card.execute(workspace_of(task), task.id)

        assert card.attachment_count == 2


@pytest.mark.integration
@pytest.mark.django_db
def test_the_wait_box_names_the_person_asked_while_they_open_the_board() -> None:
    directed = directed_request(private=True)
    card = get_task_card.execute(directed.workspace_id, directed.task_id)
    assert card.waiting is not None and card.waiting.to == directed.person

    leave_board(directed)

    card = get_task_card.execute(directed.workspace_id, directed.task_id)
    assert card.waiting is not None and card.waiting.to is None
