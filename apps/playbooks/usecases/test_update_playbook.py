import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory, a_workspace_with_a_board
from apps.boards.gateways import board_gateway
from apps.playbooks._playbook_helpers import revision_count, stored, stored_boards
from apps.playbooks.domain.entities import Revision, SaveResult, Subject
from apps.playbooks.domain.exceptions import ContentTooLong, PlaybookChanged, PlaybookNeedsABoard
from apps.playbooks.gateways import revision_gateway
from apps.playbooks.usecases import update_playbook
from apps.workspaces.factories import UserFactory, WorkspaceFactory


def _person() -> Actor:
    return Actor.person(UserFactory.create().pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdatePlaybook:
    def test_the_first_save_is_version_1_by_its_author(self) -> None:
        workspace = a_workspace_with_a_board()
        person = _person()

        result = update_playbook.execute(workspace.pk, "# Rules", base_version=0, actor=person)

        assert (result.version, result.changed, result.reverted_from_version) == (1, True, None)
        assert result.created_at is not None
        assert stored(workspace.pk) == [(1, "# Rules", "person", person.id, None)]

    def test_the_version_goes_on_the_workspace_oldest_board(self) -> None:
        workspace = a_workspace_with_a_board()
        oldest = board_gateway.oldest_board(workspace.pk)
        assert oldest is not None
        BoardFactory.create(workspace=workspace, name="A newer board")

        update_playbook.execute(workspace.pk, "v1", actor=_person())

        assert stored_boards(workspace.pk) == [oldest.pk]

    def test_a_workspace_without_boards_is_refused_and_saves_nothing(self) -> None:
        workspace = WorkspaceFactory.create()

        with pytest.raises(
            PlaybookNeedsABoard,
            match=r"^Create a board first: the playbook belongs to a board\.$",
        ):
            update_playbook.execute(workspace.pk, "# Rules", actor=_person())

        assert revision_count() == 0

    def test_each_save_is_the_version_after_its_base(self) -> None:
        workspace = a_workspace_with_a_board()
        agent = AgentFactory.create(workspace=workspace)
        update_playbook.execute(workspace.pk, "v1", base_version=0, actor=_person())

        result = update_playbook.execute(
            workspace.pk, "v2\r\n", base_version=1, actor=Actor.agent(agent.pk)
        )

        assert (result.version, result.changed) == (2, True)
        assert stored(workspace.pk)[1] == (2, "v2\n", "agent", agent.pk, None)

    def test_without_a_base_the_last_save_wins(self) -> None:
        workspace = a_workspace_with_a_board()
        update_playbook.execute(workspace.pk, "v1", actor=_person())

        assert update_playbook.execute(workspace.pk, "v2", actor=_person()).version == 2

    def test_the_same_text_saves_nothing(self) -> None:
        workspace = a_workspace_with_a_board()
        first = update_playbook.execute(workspace.pk, "same", actor=_person())

        again = update_playbook.execute(workspace.pk, "same\r\n".rstrip(), actor=_person())

        assert again == SaveResult(1, False, None, first.created_at)
        assert len(stored(workspace.pk)) == 1

    def test_an_empty_text_on_an_empty_playbook_saves_nothing(self) -> None:
        workspace = a_workspace_with_a_board()

        result = update_playbook.execute(workspace.pk, "", base_version=0, actor=_person())

        assert result == SaveResult(0, False, None, None)
        assert stored(workspace.pk) == []

    def test_clearing_the_playbook_is_a_version(self) -> None:
        workspace = a_workspace_with_a_board()
        update_playbook.execute(workspace.pk, "text", actor=_person())

        assert update_playbook.execute(workspace.pk, "", actor=_person()).version == 2
        assert stored(workspace.pk)[1][1] == ""

    def test_a_stale_base_is_refused_and_saves_nothing(self) -> None:
        workspace = a_workspace_with_a_board()
        update_playbook.execute(workspace.pk, "v1", actor=_person())
        update_playbook.execute(workspace.pk, "v2", actor=_person())

        with pytest.raises(PlaybookChanged) as error:
            update_playbook.execute(workspace.pk, "mine", base_version=1, actor=_person())

        assert (error.value.base_version, error.value.current_version) == (1, 2)
        assert [row[1] for row in stored(workspace.pk)] == ["v1", "v2"]

    def test_a_text_over_the_limit_is_refused_and_saves_nothing(self) -> None:
        workspace = a_workspace_with_a_board()
        agent = AgentFactory.create(workspace=workspace)
        event = agent_event(agent.pk, "too-long")

        with pytest.raises(ContentTooLong, match=r"at most 20000 characters \(got 20001\)"):
            update_playbook.execute(
                workspace.pk, "x" * 20_001, actor=Actor.agent(agent.pk), event=event
            )

        assert revision_count() == 0
        # The event was not used up: the agent can retry with a shorter text.
        retried = update_playbook.execute(
            workspace.pk, "short", actor=Actor.agent(agent.pk), event=event
        )
        assert retried.version == 1

    def test_one_workspace_never_touches_another_workspace_playbook(self) -> None:
        mine, theirs = a_workspace_with_a_board(), a_workspace_with_a_board()
        update_playbook.execute(theirs.pk, "theirs", actor=_person())

        result = update_playbook.execute(mine.pk, "mine", base_version=0, actor=_person())

        assert result.version == 1
        assert [row[1] for row in stored(theirs.pk)] == ["theirs"]


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdatePlaybookReplay:
    def test_replay_with_the_same_event_id_is_one_version(self) -> None:
        workspace = a_workspace_with_a_board()
        agent = AgentFactory.create(workspace=workspace)
        actor, event = Actor.agent(agent.pk), agent_event(agent.pk, "save-1")
        first = update_playbook.execute(
            workspace.pk, "v1", base_version=0, actor=actor, event=event
        )

        replayed = update_playbook.execute(
            workspace.pk, "v1", base_version=0, actor=actor, event=event
        )

        assert replayed == first
        assert stored(workspace.pk) == [(1, "v1", "agent", agent.pk, None)]

    def test_idempotent_replay_answers_the_first_result_after_someone_saved(self) -> None:
        workspace = a_workspace_with_a_board()
        agent = AgentFactory.create(workspace=workspace)
        actor, event = Actor.agent(agent.pk), agent_event(agent.pk, "save-1")
        first = update_playbook.execute(workspace.pk, "v1", actor=actor, event=event)
        update_playbook.execute(workspace.pk, "a person's v2", actor=_person())

        replayed = update_playbook.execute(workspace.pk, "v1", actor=actor, event=event)

        assert replayed == first
        assert [row[1] for row in stored(workspace.pk)] == ["v1", "a person's v2"]

    def test_replay_of_an_unchanged_save_answers_unchanged(self) -> None:
        workspace = a_workspace_with_a_board()
        agent = AgentFactory.create(workspace=workspace)
        actor, event = Actor.agent(agent.pk), agent_event(agent.pk, "noop")

        first = update_playbook.execute(workspace.pk, "", actor=actor, event=event)

        assert update_playbook.execute(workspace.pk, "", actor=actor, event=event) == first
        assert first == SaveResult(0, False, None, None)

    def test_a_conflict_does_not_use_up_the_event_id(self) -> None:
        workspace = a_workspace_with_a_board()
        agent = AgentFactory.create(workspace=workspace)
        actor, event = Actor.agent(agent.pk), agent_event(agent.pk, "save-1")
        update_playbook.execute(workspace.pk, "v1", actor=_person())
        with pytest.raises(PlaybookChanged):
            update_playbook.execute(workspace.pk, "x", base_version=0, actor=actor, event=event)

        retried = update_playbook.execute(
            workspace.pk, "x", base_version=1, actor=actor, event=event
        )

        assert retried.version == 2


def _someone_saves_right_after_the_read(
    monkeypatch: pytest.MonkeyPatch, text: str, times: int = 1
) -> None:
    """Interleave a second writer between the read and the insert, the race
    a test cannot time for real: the first read of the current version
    answers as usual, then another person's version lands (for real, in the
    database). Not a mock: both reads and inserts hit the database."""
    real_latest = revision_gateway.latest
    calls: list[Subject] = []

    def latest_then_someone_saves(subject: Subject) -> Revision | None:
        current = real_latest(subject)
        if len(calls) < times:
            calls.append(subject)
            version = 1 if current is None else current.version + 1
            revision_gateway.insert(subject, version, f"{text} {len(calls)}", _person())
        return current

    monkeypatch.setattr(revision_gateway, "latest", latest_then_someone_saves)


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdatePlaybookRace:
    def test_without_a_base_the_last_save_wins_a_race(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        workspace = a_workspace_with_a_board()
        update_playbook.execute(workspace.pk, "v1", actor=_person())
        _someone_saves_right_after_the_read(monkeypatch, "their v2")

        result = update_playbook.execute(workspace.pk, "my v3", actor=_person())

        assert (result.version, result.changed) == (3, True)
        assert [row[1] for row in stored(workspace.pk)] == ["v1", "their v2 1", "my v3"]

    def test_with_a_base_a_race_is_a_conflict(self, monkeypatch: pytest.MonkeyPatch) -> None:
        workspace = a_workspace_with_a_board()
        update_playbook.execute(workspace.pk, "v1", actor=_person())
        _someone_saves_right_after_the_read(monkeypatch, "their v2")

        with pytest.raises(PlaybookChanged) as error:
            update_playbook.execute(workspace.pk, "mine", base_version=1, actor=_person())

        assert (error.value.base_version, error.value.current_version) == (1, 2)
        # The interleaved save shares this test's transaction, so the rollback
        # takes it too; what matters is that "mine" was not saved.
        assert "mine" not in [row[1] for row in stored(workspace.pk)]

    def test_losing_twice_without_a_base_names_no_base(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        workspace = a_workspace_with_a_board()
        _someone_saves_right_after_the_read(monkeypatch, "theirs", times=2)

        with pytest.raises(PlaybookChanged) as error:
            update_playbook.execute(workspace.pk, "mine", actor=_person())

        assert str(error.value) == (
            "The playbook changed while saving (now version 2). Nothing was saved: retry."
        )
