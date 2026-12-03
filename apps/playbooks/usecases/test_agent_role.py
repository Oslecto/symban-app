from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.playbooks._playbook_helpers import revision_count, stored, stored_boards
from apps.playbooks.domain.diff import DiffHunk, LineChanges, LineKind
from apps.playbooks.domain.entities import RoleExcerpt
from apps.playbooks.domain.exceptions import ContentTooLong, PlaybookChanged, RevisionNotFound
from apps.playbooks.usecases import (
    get_agent_role,
    get_agent_role_change,
    get_playbook,
    list_agent_role_revisions,
    list_role_excerpts,
    revert_agent_role,
    update_agent_role,
    update_playbook,
)
from apps.workspaces.factories import UserFactory

if TYPE_CHECKING:
    from apps.agents.models import Agent


def _person() -> Actor:
    return Actor.person(UserFactory.create().pk)


@pytest.fixture
def coder(db: None) -> "Agent":
    return AgentFactory.create(name="Coder", color="indigo")


def _role(agent: "Agent") -> list[tuple[int, str, str, int | None, int | None]]:
    return stored(agent.workspace_id, agent.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateAgentRole:
    def test_any_agent_of_the_workspace_writes_any_role(self, coder: "Agent") -> None:
        ceo = AgentFactory.create(workspace_id=coder.workspace_id, name="CEO")

        result = update_agent_role.execute(
            coder.workspace_id, coder.pk, "# Coder", base_version=0, actor=Actor.agent(ceo.pk)
        )

        assert (result.version, result.changed) == (1, True)
        assert _role(coder) == [(1, "# Coder", "agent", ceo.pk, None)]

    def test_the_version_goes_on_the_agent_board(self, coder: "Agent") -> None:
        # K57.1: a role follows its agent, even off the workspace's oldest board.
        newer = BoardFactory.create(workspace_id=coder.workspace_id)
        scanner = AgentFactory.create(workspace_id=coder.workspace_id, board=newer)

        update_agent_role.execute(coder.workspace_id, scanner.pk, "# Scan", actor=_person())

        assert stored_boards(coder.workspace_id, scanner.pk) == [newer.pk]

    def test_a_role_is_not_the_playbook_and_each_agent_has_its_own(self, coder: "Agent") -> None:
        reviewer = AgentFactory.create(workspace_id=coder.workspace_id)
        update_playbook.execute(coder.workspace_id, "playbook", actor=_person())

        update_agent_role.execute(coder.workspace_id, coder.pk, "coder role", actor=_person())

        assert [row[1] for row in _role(coder)] == ["coder role"]
        assert _role(reviewer) == []
        playbook = get_playbook.execute(coder.workspace_id)
        assert playbook is not None
        assert (playbook.version, playbook.content) == (1, "playbook")

    def test_a_role_over_10000_characters_is_refused(self, coder: "Agent") -> None:
        with pytest.raises(ContentTooLong, match=r"^Role must be at most 10000 characters"):
            update_agent_role.execute(coder.workspace_id, coder.pk, "x" * 10_001, actor=_person())

        assert revision_count() == 0

    def test_a_stale_base_is_refused(self, coder: "Agent") -> None:
        update_agent_role.execute(coder.workspace_id, coder.pk, "v1", actor=_person())

        with pytest.raises(PlaybookChanged, match="the role is at version 1"):
            update_agent_role.execute(
                coder.workspace_id, coder.pk, "v2", base_version=0, actor=_person()
            )

        assert len(_role(coder)) == 1

    def test_an_agent_of_another_workspace_is_not_found_and_nothing_is_saved(
        self, coder: "Agent"
    ) -> None:
        foreign = AgentFactory.create()

        with pytest.raises(AgentNotFound):
            update_agent_role.execute(coder.workspace_id, foreign.pk, "hijack", actor=_person())

        assert revision_count() == 0

    def test_replay_with_the_same_event_id_is_one_version(self, coder: "Agent") -> None:
        actor, event = Actor.agent(coder.pk), agent_event(coder.pk, "role-1")
        first = update_agent_role.execute(
            coder.workspace_id, coder.pk, "v1", actor=actor, event=event
        )
        update_agent_role.execute(coder.workspace_id, coder.pk, "a person's v2", actor=_person())

        replayed = update_agent_role.execute(
            coder.workspace_id, coder.pk, "v1", actor=actor, event=event
        )

        assert replayed == first
        assert [row[1] for row in _role(coder)] == ["v1", "a person's v2"]


@pytest.mark.integration
@pytest.mark.django_db
class TestRevertAgentRole:
    def test_restores_an_old_version_by_who_reverted(self, coder: "Agent") -> None:
        for text in ("v1", "v2"):
            update_agent_role.execute(coder.workspace_id, coder.pk, text, actor=_person())

        result = revert_agent_role.execute(
            coder.workspace_id, coder.pk, 1, base_version=2, actor=Actor.agent(coder.pk)
        )

        assert (result.version, result.reverted_from_version) == (3, 1)
        assert _role(coder)[2] == (3, "v1", "agent", coder.pk, 1)

    def test_a_missing_version_is_refused(self, coder: "Agent") -> None:
        with pytest.raises(RevisionNotFound, match=r"\(latest is 0\)"):
            revert_agent_role.execute(coder.workspace_id, coder.pk, 1, actor=_person())

    def test_idempotent_replay_is_one_version(self, coder: "Agent") -> None:
        for text in ("v1", "v2"):
            update_agent_role.execute(coder.workspace_id, coder.pk, text, actor=_person())
        actor, event = Actor.agent(coder.pk), agent_event(coder.pk, "revert-1")

        first = revert_agent_role.execute(coder.workspace_id, coder.pk, 1, actor=actor, event=event)
        replayed = revert_agent_role.execute(
            coder.workspace_id, coder.pk, 1, actor=actor, event=event
        )

        assert replayed == first
        assert len(_role(coder)) == 3

    def test_an_agent_of_another_workspace_is_not_found(self, coder: "Agent") -> None:
        foreign = AgentFactory.create()
        update_agent_role.execute(foreign.workspace_id, foreign.pk, "theirs", actor=_person())

        with pytest.raises(AgentNotFound):
            revert_agent_role.execute(coder.workspace_id, foreign.pk, 1, actor=_person())

        assert len(_role(foreign)) == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestReadAgentRole:
    def test_an_agent_without_a_role_has_no_version(self, coder: "Agent") -> None:
        role = get_agent_role.execute(coder.workspace_id, coder.pk)

        assert (role.agent_id, role.agent_name, role.agent_color) == (coder.pk, "Coder", "indigo")
        assert role.revision is None

    def test_reads_the_current_and_an_older_version(self, coder: "Agent") -> None:
        for text in ("v1", "v2"):
            update_agent_role.execute(coder.workspace_id, coder.pk, text, actor=_person())

        current = get_agent_role.execute(coder.workspace_id, coder.pk).revision
        older = get_agent_role.execute(coder.workspace_id, coder.pk, version=1).revision

        assert current is not None and older is not None
        assert (current.version, current.content, older.content) == (2, "v2", "v1")

    def test_lists_the_role_history_newest_first(self, coder: "Agent") -> None:
        for text in ("a", "a\nb"):
            update_agent_role.execute(coder.workspace_id, coder.pk, text, actor=_person())

        summaries = list_agent_role_revisions.execute(coder.workspace_id, coder.pk)

        assert [(s.version, s.changes) for s in summaries] == [
            (2, LineChanges(1, 0)),
            (1, LineChanges(1, 0)),
        ]

    def test_another_workspace_agent_role_is_never_read(self, coder: "Agent") -> None:
        foreign = AgentFactory.create()
        update_agent_role.execute(foreign.workspace_id, foreign.pk, "theirs", actor=_person())

        with pytest.raises(AgentNotFound):
            get_agent_role.execute(coder.workspace_id, foreign.pk)
        with pytest.raises(AgentNotFound):
            list_agent_role_revisions.execute(coder.workspace_id, foreign.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestRoleExcerptsAndChanges:
    def test_lists_the_start_of_each_current_role_of_the_workspace(self, coder: "Agent") -> None:
        reviewer = AgentFactory.create(workspace_id=coder.workspace_id)
        idle = AgentFactory.create(workspace_id=coder.workspace_id)
        foreign = AgentFactory.create()
        update_agent_role.execute(coder.workspace_id, coder.pk, "old", actor=_person())
        update_agent_role.execute(coder.workspace_id, coder.pk, "a\nb\nc\nd", actor=_person())
        update_agent_role.execute(coder.workspace_id, reviewer.pk, "# Review", actor=_person())
        update_agent_role.execute(coder.workspace_id, idle.pk, "x", actor=_person())
        update_agent_role.execute(coder.workspace_id, idle.pk, "  ", actor=_person())
        update_agent_role.execute(foreign.workspace_id, foreign.pk, "theirs", actor=_person())

        excerpts = list_role_excerpts.execute(coder.workspace_id)

        assert excerpts == {
            coder.pk: RoleExcerpt("a\nb\nc", truncated=True),
            reviewer.pk: RoleExcerpt("# Review", truncated=False),
        }

    def test_a_version_of_a_role_is_diffed_against_the_one_before(self, coder: "Agent") -> None:
        for text in ("a", "a\nb"):
            update_agent_role.execute(coder.workspace_id, coder.pk, text, actor=_person())

        change = get_agent_role_change.execute(coder.workspace_id, coder.pk, 2)

        assert change.hunks == (
            DiffHunk(LineKind.SAME, ("a",)),
            DiffHunk(LineKind.ADDED, ("b",)),
        )
        assert change.is_current is True

    def test_another_workspace_agent_role_change_is_not_found(self, coder: "Agent") -> None:
        foreign = AgentFactory.create()
        update_agent_role.execute(foreign.workspace_id, foreign.pk, "theirs", actor=_person())

        with pytest.raises(AgentNotFound):
            get_agent_role_change.execute(coder.workspace_id, foreign.pk, 1)
