from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.integrations.factories import IntegrationFactory
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks._mention_helpers import INVALID, cast, token
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.exceptions import InvalidComment, InvalidMention, TaskNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import add_comment
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _workspace_id(task: "Task") -> int:
    return task.column.board.workspace_id


@pytest.mark.integration
@pytest.mark.django_db
class TestAddComment:
    def test_a_person_comments_with_line_breaks_kept(self, task: "Task") -> None:
        user = MembershipFactory.create(
            workspace_id=_workspace_id(task), user__first_name="Ana", user__last_name="Lima"
        ).user
        ana = Actor.person(user.pk)

        entry = add_comment.execute(_workspace_id(task), task.id, " Done:\n- tests \n", actor=ana)

        assert timeline(task.id) == [("comment", ana, "Done:\n- tests", {})]
        assert (entry.kind, entry.author.name, entry.author.kind, entry.text) == (
            ActivityKind.COMMENT,
            "Ana Lima",
            "person",
            "Done:\n- tests",
        )

    def test_an_integration_comments_as_itself(self, task: "Task") -> None:
        # K134.2: "New occurrence" comments are the integration's own.
        integration = IntegrationFactory.create(column=task.column, name="Sentry")
        sentry = Actor.integration(integration.pk)

        entry = add_comment.execute(_workspace_id(task), task.id, "New occurrence", actor=sentry)

        assert timeline(task.id) == [("comment", sentry, "New occurrence", {})]
        assert (entry.author.kind, entry.author.id, entry.author.name, entry.author.color) == (
            "integration",
            integration.pk,
            "Sentry",
            "",
        )

    def test_an_agent_comments_as_itself(self, task: "Task") -> None:
        agent = AgentFactory.create(workspace_id=_workspace_id(task), name="Coder", color="blue")

        entry = add_comment.execute(
            _workspace_id(task), task.id, "On it", actor=Actor.agent(agent.id)
        )

        assert (entry.author.kind, entry.author.id, entry.author.name, entry.author.color) == (
            "agent",
            agent.id,
            "Coder",
            "blue",
        )

    def test_replay_with_the_same_event_id_adds_one_comment(self, task: "Task") -> None:
        agent = Actor.agent(AgentFactory.create(workspace_id=_workspace_id(task)).id)
        event = agent_event(agent.id, "comment-1")

        first = add_comment.execute(_workspace_id(task), task.id, "On it", actor=agent, event=event)
        second = add_comment.execute(
            _workspace_id(task), task.id, "On it", actor=agent, event=event
        )

        assert second == first
        assert len(timeline(task.id)) == 1

    def test_rejects_an_empty_comment_and_stores_nothing(self, task: "Task") -> None:
        with pytest.raises(InvalidComment, match=r"^A comment needs some text\.$"):
            add_comment.execute(_workspace_id(task), task.id, "  \n ", actor=Actor.person(1))

        assert activity_count() == 0

    def test_takes_15000_characters_and_refuses_15001(self, task: "Task") -> None:
        # K430: three times the old 5000, asked for by the owner.
        ana = Actor.person(MembershipFactory.create(workspace_id=_workspace_id(task)).user.pk)

        add_comment.execute(_workspace_id(task), task.id, "x" * 15000, actor=ana)
        with pytest.raises(InvalidComment, match=r"^A comment must be at most 15000 characters\.$"):
            add_comment.execute(_workspace_id(task), task.id, "y" * 15001, actor=ana)

        assert [entry[2] for entry in timeline(task.id)] == ["x" * 15000]

    def test_a_task_of_another_workspace_reads_as_missing(self, task: "Task") -> None:
        agent = Actor.agent(AgentFactory.create(workspace_id=_workspace_id(task)).id)
        event = agent_event(agent.id, "comment-1")

        with pytest.raises(TaskNotFound):
            add_comment.execute(
                WorkspaceFactory.create().id, task.id, "Hi", actor=agent, event=event
            )
        add_comment.execute(_workspace_id(task), task.id, "Hi", actor=agent, event=event)

        assert [entry[2] for entry in timeline(task.id)] == ["Hi"]


@pytest.mark.integration
@pytest.mark.django_db
class TestMentions:
    def test_records_the_mentions_of_the_comment(self, task: "Task") -> None:
        who = cast(task.column.board)
        text = f"{token(who.agent)} and {token(who.member)}, see {token(who.agent)}"

        entry = add_comment.execute(_workspace_id(task), task.id, text, actor=a_person())

        expected = {"mentions": [who.agent_json(), who.member_json()]}
        assert timeline(task.id)[0][3] == expected
        assert entry.payload == expected

    def test_a_mention_in_code_is_text(self, task: "Task") -> None:
        add_comment.execute(_workspace_id(task), task.id, "`@[x](agent:1)`", actor=a_person())

        assert timeline(task.id)[0][3] == {}

    @pytest.mark.parametrize("name", INVALID)
    def test_refuses_a_mention_of_someone_it_cannot_name(self, task: "Task", name: str) -> None:
        who = cast(task.column.board)
        ref = who.invalid(name)
        text = f"{token(who.member)} {token(ref)}"

        with pytest.raises(InvalidMention, match=rf"^Cannot mention {ref.kind}:{ref.id}: "):
            add_comment.execute(_workspace_id(task), task.id, text, actor=a_person())

        assert activity_count() == 0

    def test_replay_of_a_refused_mention_stores_nothing(self, task: "Task") -> None:
        # K412: an agent retrying a comment that names someone who does not
        # open the board is refused each time, and nothing is recorded.
        who = cast(task.column.board)
        agent = Actor.agent(who.agent.id)
        event = agent_event(agent.id, "no-access-1")
        text = f"cc {token(who.no_access)}"

        for _ in range(2):
            with pytest.raises(InvalidMention):
                add_comment.execute(_workspace_id(task), task.id, text, actor=agent, event=event)

        assert activity_count() == 0

    def test_replay_add_comment_mentions_once(self, task: "Task") -> None:
        who = cast(task.column.board)
        agent = Actor.agent(who.agent.id)
        event = agent_event(agent.id, "mention-1")
        text = f"cc {token(who.member)}"

        first = add_comment.execute(_workspace_id(task), task.id, text, actor=agent, event=event)
        second = add_comment.execute(_workspace_id(task), task.id, text, actor=agent, event=event)

        assert second == first
        [comment] = timeline(task.id)
        assert comment[3]["mentions"] == [who.member_json()]
