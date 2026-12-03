from typing import TYPE_CHECKING

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.agents.domain.actors import ActorKind
from apps.agents.domain.credentials import CredentialKind
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.integrations.factories import IntegrationFactory
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.approvals import ApprovalState
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.domain.tags import PALETTE
from apps.tasks.factories import TaskFactory
from apps.tasks.models import (
    ACTIVITY_KINDS,
    ACTOR_KINDS,
    AGENT_STATUSES,
    APPROVAL_STATES,
    CREDENTIAL_KINDS,
    TAG_COLORS,
    Activity,
    ApprovalRequest,
    Tag,
    TaskAssignee,
    TaskTag,
)
from apps.workspaces.factories import UserFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.mark.unit
def test_model_statuses_mirror_the_domain() -> None:
    assert tuple(status.value for status in AgentStatus) == AGENT_STATUSES
    assert TAG_COLORS == PALETTE
    assert tuple(kind.value for kind in CredentialKind) == CREDENTIAL_KINDS


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskAssigneeConstraints:
    def test_two_agents_on_one_task_keep_their_own_status(self) -> None:
        task = TaskFactory.create()
        coder, reviewer = AgentFactory.create(), AgentFactory.create()
        TaskAssignee.objects.create(task=task, agent=coder, agent_status="working")
        TaskAssignee.objects.create(task=task, agent=reviewer, agent_status="error")

        statuses = TaskAssignee.objects.filter(task=task).values_list("agent_id", "agent_status")
        assert sorted(statuses) == sorted([(coder.id, "working"), (reviewer.id, "error")])

    def test_status_defaults_to_none(self) -> None:
        row = TaskAssignee.objects.create(task=TaskFactory.create(), agent=AgentFactory.create())

        assert TaskAssignee.objects.get(pk=row.pk).agent_status == "none"

    @pytest.mark.parametrize(
        ("with_person", "with_agent"), [(True, True), (False, False)], ids=["both", "neither"]
    )
    def test_needs_exactly_one_of_person_or_agent(
        self, with_person: bool, with_agent: bool
    ) -> None:
        person = UserFactory.create() if with_person else None
        agent = AgentFactory.create() if with_agent else None

        with (
            pytest.raises(IntegrityError, match="assignee_is_a_person_or_an_agent"),
            transaction.atomic(),
        ):
            TaskAssignee.objects.create(task=TaskFactory.create(), person=person, agent=agent)

    def test_rejects_a_status_on_a_person(self) -> None:
        with (
            pytest.raises(IntegrityError, match="person_assignee_has_no_status"),
            transaction.atomic(),
        ):
            TaskAssignee.objects.create(
                task=TaskFactory.create(), person=UserFactory.create(), agent_status="working"
            )

    def test_rejects_an_unknown_status(self) -> None:
        with (
            pytest.raises(IntegrityError, match="assignee_agent_status_is_known"),
            transaction.atomic(),
        ):
            TaskAssignee.objects.create(
                task=TaskFactory.create(), agent=AgentFactory.create(), agent_status="waiting"
            )

    def test_rejects_the_same_person_twice(self) -> None:
        task, person = TaskFactory.create(), UserFactory.create()
        TaskAssignee.objects.create(task=task, person=person)

        with pytest.raises(IntegrityError, match="unique_person_per_task"), transaction.atomic():
            TaskAssignee.objects.create(task=task, person=person)

    def test_rejects_the_same_agent_twice(self) -> None:
        task, agent = TaskFactory.create(), AgentFactory.create()
        TaskAssignee.objects.create(task=task, agent=agent)

        with pytest.raises(IntegrityError, match="unique_agent_per_task"), transaction.atomic():
            TaskAssignee.objects.create(task=task, agent=agent)


@pytest.mark.unit
def test_model_approval_states_mirror_the_domain() -> None:
    assert tuple(state.value for state in ApprovalState) == APPROVAL_STATES


@pytest.mark.integration
@pytest.mark.django_db
class TestApprovalRequestConstraints:
    def _request(self, task: "Task", state: str = "open") -> ApprovalRequest:
        return ApprovalRequest.objects.create(
            task=task, agent=AgentFactory.create(), question="Send it?", state=state, answer="Ok"
        )

    def test_a_second_open_request_on_the_same_task_cannot_be_persisted(self) -> None:
        task = TaskFactory.create()
        self._request(task)

        with (
            pytest.raises(IntegrityError, match="one_open_approval_request_per_task"),
            transaction.atomic(),
        ):
            self._request(task)

    def test_closed_requests_do_not_count_against_the_open_one(self) -> None:
        task = TaskFactory.create()
        for state in ("superseded", "superseded", "approved", "replied"):
            self._request(task, state)

        self._request(task)

        assert ApprovalRequest.objects.filter(task=task).count() == 5

    def test_other_tasks_have_their_own_open_request(self) -> None:
        self._request(TaskFactory.create())
        self._request(TaskFactory.create())

        assert ApprovalRequest.objects.filter(state="open").count() == 2

    def test_rejects_an_unknown_state(self) -> None:
        with (
            pytest.raises(IntegrityError, match="approval_request_state_is_known"),
            transaction.atomic(),
        ):
            self._request(TaskFactory.create(), "waiting")


@pytest.mark.integration
@pytest.mark.django_db
class TestApprovalAnswerConstraints:
    def _create(self, **fields: object) -> ApprovalRequest:
        return ApprovalRequest.objects.create(
            task=TaskFactory.create(), agent=AgentFactory.create(), question="Go?", **fields
        )

    def test_an_answer_by_a_person_or_by_an_agent_is_kept(self) -> None:
        by_person = self._create(state="approved", answered_by_person=UserFactory.create())
        by_agent = self._create(
            state="replied", answer="No", answered_by_agent=AgentFactory.create()
        )

        assert ApprovalRequest.objects.filter(pk__in=[by_person.pk, by_agent.pk]).count() == 2

    def test_rejects_two_answerers(self) -> None:
        with (
            pytest.raises(IntegrityError, match="approval_answered_by_one_actor"),
            transaction.atomic(),
        ):
            self._create(
                state="approved",
                answered_by_person=UserFactory.create(),
                answered_by_agent=AgentFactory.create(),
            )

    @pytest.mark.parametrize("state", ["open", "superseded"])
    def test_rejects_an_answerer_on_an_unanswered_request(self, state: str) -> None:
        with (
            pytest.raises(IntegrityError, match="approval_answerer_only_when_answered"),
            transaction.atomic(),
        ):
            self._create(state=state, answered_by_person=UserFactory.create())

    def test_rejects_a_reply_without_text(self) -> None:
        with (
            pytest.raises(IntegrityError, match="approval_reply_has_text"),
            transaction.atomic(),
        ):
            self._create(state="replied", answer="", answered_by_person=UserFactory.create())

    def test_rejects_multiple_without_options(self) -> None:
        with (
            pytest.raises(IntegrityError, match="approval_multiple_needs_options"),
            transaction.atomic(),
        ):
            self._create(multiple=True)

    @pytest.mark.parametrize("state", ["open", "replied"])
    def test_rejects_choices_unless_approved(self, state: str) -> None:
        answerer = {} if state == "open" else {"answered_by_person": UserFactory.create()}
        with (
            pytest.raises(IntegrityError, match="approval_choices_only_when_approved"),
            transaction.atomic(),
        ):
            self._create(state=state, answer="No", options=["A1", "B1"], choices=["A"], **answerer)

    def test_keeps_the_options_and_choices_of_an_approval(self) -> None:
        request = self._create(
            state="approved",
            options=["Ship", "Wait"],
            multiple=True,
            choices=["A", "B"],
            answered_by_person=UserFactory.create(),
        )

        request.refresh_from_db()
        assert (request.options, request.multiple, request.choices) == (
            ["Ship", "Wait"],
            True,
            ["A", "B"],
        )


@pytest.mark.unit
def test_model_activity_kinds_mirror_the_domain() -> None:
    assert tuple(kind.value for kind in ActivityKind) == ACTIVITY_KINDS


@pytest.mark.integration
@pytest.mark.django_db
class TestActivityConstraints:
    def _create(self, **fields: object) -> Activity:
        return Activity.objects.create(task=TaskFactory.create(), kind="comment", **fields)

    def test_keeps_an_entry_by_a_person_an_agent_or_the_system(self) -> None:
        entries = [
            self._create(actor_kind="person", actor_person=UserFactory.create()),
            self._create(actor_kind="agent", actor_agent=AgentFactory.create()),
            self._create(actor_kind="system"),
        ]

        assert Activity.objects.filter(pk__in=[e.pk for e in entries]).count() == 3

    def test_a_deleted_person_leaves_the_entry_without_its_author(self) -> None:
        person = UserFactory.create()
        entry = self._create(actor_kind="person", actor_person=person, text="Hi")

        person.delete()

        entry.refresh_from_db()
        assert (entry.actor_kind, entry.actor_person_id, entry.text) == ("person", None, "Hi")

    @pytest.mark.parametrize(
        ("actor_kind", "with_person", "with_agent"),
        [("person", False, True), ("agent", True, False), ("system", True, False)],
        ids=["person-with-agent", "agent-with-person", "system-with-person"],
    )
    def test_the_actor_fields_match_the_actor_kind(
        self, actor_kind: str, with_person: bool, with_agent: bool
    ) -> None:
        person = UserFactory.create() if with_person else None
        agent = AgentFactory.create() if with_agent else None

        with (
            pytest.raises(IntegrityError, match="activity_actor_matches_kind"),
            transaction.atomic(),
        ):
            self._create(actor_kind=actor_kind, actor_person=person, actor_agent=agent)

    def test_rejects_an_unknown_kind(self) -> None:
        with pytest.raises(IntegrityError, match="activity_kind_is_known"), transaction.atomic():
            Activity.objects.create(task=TaskFactory.create(), kind="deleted", actor_kind="system")

    def test_rejects_an_unknown_actor_kind(self) -> None:
        with (
            pytest.raises(IntegrityError, match="activity_actor_kind_is_known"),
            transaction.atomic(),
        ):
            self._create(actor_kind="robot")


@pytest.mark.unit
def test_model_actor_kinds_mirror_the_domain_and_the_system() -> None:
    domain = tuple(kind.value for kind in ActorKind)

    assert (*domain, "system") == ACTOR_KINDS


@pytest.mark.integration
@pytest.mark.django_db
class TestIntegrationActorConstraints:
    """K134.2: an integration authors an entry through its own FK; every
    other actor FK stays empty, and its FK stays empty for every other kind."""

    def _create(self, **fields: object) -> Activity:
        return Activity.objects.create(task=TaskFactory.create(), kind="created", **fields)

    def test_keeps_an_entry_by_an_integration(self) -> None:
        integration = IntegrationFactory.create()

        entry = self._create(actor_kind="integration", actor_integration=integration)

        entry.refresh_from_db()
        assert (entry.actor_kind, entry.actor_integration_id) == ("integration", integration.pk)

    def test_a_deleted_integration_leaves_the_entry_without_its_author(self) -> None:
        integration = IntegrationFactory.create()
        entry = self._create(actor_kind="integration", actor_integration=integration)

        integration.delete()

        entry.refresh_from_db()
        assert (entry.actor_kind, entry.actor_integration_id) == ("integration", None)

    @pytest.mark.parametrize(
        ("actor_kind", "other_fk"),
        [
            ("integration", "actor_person"),
            ("integration", "actor_agent"),
            ("person", "actor_integration"),
            ("agent", "actor_integration"),
            ("system", "actor_integration"),
        ],
    )
    def test_the_actor_fields_match_the_actor_kind(self, actor_kind: str, other_fk: str) -> None:
        others = {
            "actor_person": UserFactory.create,
            "actor_agent": AgentFactory.create,
            "actor_integration": IntegrationFactory.create,
        }
        with (
            pytest.raises(IntegrityError, match="activity_actor_matches_kind"),
            transaction.atomic(),
        ):
            self._create(actor_kind=actor_kind, **{other_fk: others[other_fk]()})


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedTaskConstraints:
    """An archived task has left its column's order (#20): no position. A
    task on the board always has one."""

    def test_an_archived_task_without_a_position_is_kept(self) -> None:
        task = TaskFactory.create(position=None, archived_at=timezone.now())

        assert task.position is None

    def test_rejects_an_archived_task_with_a_position(self) -> None:
        with (
            pytest.raises(IntegrityError, match="archived_task_has_no_position"),
            transaction.atomic(),
        ):
            TaskFactory.create(position=0, archived_at=timezone.now())

    def test_rejects_a_task_on_the_board_without_a_position(self) -> None:
        with (
            pytest.raises(IntegrityError, match="archived_task_has_no_position"),
            transaction.atomic(),
        ):
            TaskFactory.create(position=None)

    def test_several_archived_tasks_share_a_column(self) -> None:
        task = TaskFactory.create(position=None, archived_at=timezone.now())

        TaskFactory.create(column=task.column, position=None, archived_at=timezone.now())

        assert task.column.tasks.count() == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskParent:
    def test_a_task_cannot_be_its_own_parent(self) -> None:
        task = TaskFactory.create()
        task.parent = task

        with (
            transaction.atomic(),
            pytest.raises(IntegrityError, match="task_is_not_its_own_parent"),
        ):
            task.save()

    def test_deleting_the_parent_keeps_its_subtasks(self) -> None:
        parent = TaskFactory.create()
        child = TaskFactory.create(column=parent.column, parent=parent)

        parent.delete()

        child.refresh_from_db()
        assert child.parent_id is None

    def test_archived_with_is_only_set_while_archived(self) -> None:
        parent = TaskFactory.create()
        child = TaskFactory.create(column=parent.column, parent=parent)
        child.archived_with = parent

        with (
            transaction.atomic(),
            pytest.raises(IntegrityError, match="archived_with_only_while_archived"),
        ):
            child.save()


@pytest.mark.integration
@pytest.mark.django_db
class TestTagConstraints:
    def test_names_are_unique_per_board_ignoring_case(self) -> None:
        task = TaskFactory.create()
        Tag.objects.create(board=task.board, name="P0", color="red", position=0)
        Tag.objects.create(board=BoardFactory.create(), name="p0", color="blue", position=0)

        with (
            transaction.atomic(),
            pytest.raises(IntegrityError, match="unique_tag_name_ci_per_board"),
        ):
            Tag.objects.create(board=task.board, name="p0", color="blue", position=1)

    def test_colour_must_be_a_palette_key_and_the_name_cannot_be_empty(self) -> None:
        board = TaskFactory.create().board
        with (
            transaction.atomic(),
            pytest.raises(IntegrityError, match="tag_color_is_palette_key"),
        ):
            Tag.objects.create(board=board, name="P0", color="purple", position=0)
        with (
            transaction.atomic(),
            pytest.raises(IntegrityError, match="tag_name_is_not_empty"),
        ):
            Tag.objects.create(board=board, name="", color="red", position=0)

    def test_a_tag_has_at_most_one_creator(self) -> None:
        task = TaskFactory.create()
        with (
            transaction.atomic(),
            pytest.raises(IntegrityError, match="tag_created_by_at_most_one"),
        ):
            Tag.objects.create(
                board=task.board,
                name="P0",
                color="red",
                position=0,
                created_by_person=UserFactory.create(),
                created_by_agent=AgentFactory.create(board=task.board),
            )

    def test_a_link_cannot_pair_a_task_with_another_boards_tag(self) -> None:
        task = TaskFactory.create()
        tag = Tag.objects.create(board=BoardFactory.create(), name="P0", color="violet", position=0)

        with (
            transaction.atomic(),
            pytest.raises(IntegrityError, match="tasktag_tag_board"),
        ):
            TaskTag.objects.create(task=task, tag=tag, board=task.board)
