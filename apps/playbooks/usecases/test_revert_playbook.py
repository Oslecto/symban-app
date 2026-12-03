import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.boards.factories import a_workspace_with_a_board
from apps.playbooks._playbook_helpers import stored
from apps.playbooks.domain.entities import SaveResult
from apps.playbooks.domain.exceptions import PlaybookChanged, RevisionNotFound
from apps.playbooks.usecases import revert_playbook, update_playbook
from apps.workspaces.factories import UserFactory


def _person() -> Actor:
    return Actor.person(UserFactory.create().pk)


def _with_versions(*texts: str) -> int:
    workspace = a_workspace_with_a_board()
    for text in texts:
        update_playbook.execute(workspace.pk, text, actor=_person())
    return workspace.pk


@pytest.mark.integration
@pytest.mark.django_db
class TestRevertPlaybook:
    def test_restores_an_old_text_as_a_new_version_by_who_reverted(self) -> None:
        workspace_id = _with_versions("v1", "v2", "v3")
        agent = AgentFactory.create(workspace_id=workspace_id)

        result = revert_playbook.execute(
            workspace_id, 1, base_version=3, actor=Actor.agent(agent.pk)
        )

        assert (result.version, result.changed, result.reverted_from_version) == (4, True, 1)
        assert stored(workspace_id)[3] == (4, "v1", "agent", agent.pk, 1)
        assert [row[1] for row in stored(workspace_id)] == ["v1", "v2", "v3", "v1"]

    def test_restoring_the_current_text_saves_nothing(self) -> None:
        workspace_id = _with_versions("v1", "v2", "v1")

        result = revert_playbook.execute(workspace_id, 1, actor=_person())

        assert (result.version, result.changed) == (3, False)
        assert len(stored(workspace_id)) == 3

    def test_a_version_that_does_not_exist_is_refused(self) -> None:
        workspace_id = _with_versions("v1", "v2")

        with pytest.raises(RevisionNotFound) as error:
            revert_playbook.execute(workspace_id, 12, actor=_person())

        assert str(error.value) == "Version 12 does not exist (latest is 2)."
        assert len(stored(workspace_id)) == 2

    def test_an_empty_playbook_has_nothing_to_restore(self) -> None:
        workspace_id = _with_versions()

        with pytest.raises(RevisionNotFound, match=r"\(latest is 0\)"):
            revert_playbook.execute(workspace_id, 1, actor=_person())

    def test_a_stale_base_is_refused(self) -> None:
        workspace_id = _with_versions("v1", "v2")

        with pytest.raises(PlaybookChanged):
            revert_playbook.execute(workspace_id, 1, base_version=1, actor=_person())

        assert len(stored(workspace_id)) == 2

    def test_cannot_restore_another_workspace_version(self) -> None:
        theirs = _with_versions("their secret rules")
        mine = _with_versions()

        with pytest.raises(RevisionNotFound):
            revert_playbook.execute(mine, 1, actor=_person())

        assert stored(mine) == []
        assert len(stored(theirs)) == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestRevertPlaybookReplay:
    def test_replay_with_the_same_event_id_is_one_version(self) -> None:
        workspace_id = _with_versions("v1", "v2")
        agent = AgentFactory.create(workspace_id=workspace_id)
        actor, event = Actor.agent(agent.pk), agent_event(agent.pk, "revert-1")
        first = revert_playbook.execute(workspace_id, 1, actor=actor, event=event)

        replayed = revert_playbook.execute(workspace_id, 1, actor=actor, event=event)

        assert replayed == first == SaveResult(3, True, 1, first.created_at)
        assert [row[1] for row in stored(workspace_id)] == ["v1", "v2", "v1"]

    def test_idempotent_replay_after_someone_saved_saves_nothing(self) -> None:
        workspace_id = _with_versions("v1", "v2")
        agent = AgentFactory.create(workspace_id=workspace_id)
        actor, event = Actor.agent(agent.pk), agent_event(agent.pk, "revert-1")
        first = revert_playbook.execute(workspace_id, 1, actor=actor, event=event)
        update_playbook.execute(workspace_id, "v4", actor=_person())

        assert revert_playbook.execute(workspace_id, 1, actor=actor, event=event) == first
        assert [row[1] for row in stored(workspace_id)] == ["v1", "v2", "v1", "v4"]
