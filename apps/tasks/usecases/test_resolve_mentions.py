import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent, update_agent
from apps.boards.factories import a_workspace_with_a_board
from apps.tasks.usecases import resolve_mentions
from apps.workspaces.factories import MembershipFactory, UserFactory, a_person
from core.rich_text import MentionChip, MentionRef


@pytest.mark.integration
@pytest.mark.django_db
class TestResolveMentions:
    def test_names_each_mention_as_it_is_now(self) -> None:
        workspace = a_workspace_with_a_board()
        agent = AgentFactory.create(workspace=workspace, name="Design", color="orange")
        ana = MembershipFactory.create(
            workspace=workspace, user=UserFactory.create(first_name="Ana", last_name="Lima")
        ).user
        texts = [f"@[Old](agent:{agent.id})", f"cc @[Ana](person:{ana.id})"]

        chips = resolve_mentions.execute(workspace.id, texts, reader_id=None)

        assert chips == {
            MentionRef("agent", agent.id): MentionChip("Design", color="orange"),
            MentionRef("person", ana.id): MentionChip("Ana Lima"),
        }

    def test_a_renamed_agent_shows_its_new_name(self) -> None:
        workspace = a_workspace_with_a_board()
        agent = AgentFactory.create(workspace=workspace, name="Design", color="orange")
        update_agent.execute(workspace.id, agent.id, name="Designer", actor=Actor.agent(agent.id))

        chips = resolve_mentions.execute(workspace.id, [f"@[Design](agent:{agent.id})"], None)

        assert chips == {MentionRef("agent", agent.id): MentionChip("Designer", color="orange")}

    def test_an_archived_agent_is_still_named_and_marked(self) -> None:
        workspace = a_workspace_with_a_board()
        agent = AgentFactory.create(workspace=workspace, name="Old bot", color="blue")
        archive_agent.execute(workspace.id, agent.id, actor=a_person())

        chips = resolve_mentions.execute(workspace.id, [f"@[x](agent:{agent.id})"], None)

        assert chips == {
            MentionRef("agent", agent.id): MentionChip("Old bot", color="blue", archived=True)
        }

    def test_the_reader_is_marked(self) -> None:
        workspace = a_workspace_with_a_board()
        ana = MembershipFactory.create(workspace=workspace).user

        chips = resolve_mentions.execute(workspace.id, [f"@[Ana](person:{ana.id})"], ana.id)

        assert chips[MentionRef("person", ana.id)].me is True

    def test_nobody_outside_the_workspace_is_named(self) -> None:
        workspace = a_workspace_with_a_board()
        their_agent = AgentFactory.create(name="Their agent")
        their_person = MembershipFactory.create().user
        no_one = UserFactory.create()
        texts = [
            f"@[a](agent:{their_agent.id}) @[b](person:{their_person.id})",
            f"@[c](person:{no_one.id}) @[d](agent:999999)",
        ]

        assert resolve_mentions.execute(workspace.id, texts, None) == {}

    def test_texts_without_mentions_cost_no_query(self) -> None:
        workspace = a_workspace_with_a_board()

        with CaptureQueriesContext(connection) as queries:
            chips = resolve_mentions.execute(workspace.id, ["no one", "`@[x](agent:1)`"], None)

        assert chips == {}
        assert len(queries) == 0
