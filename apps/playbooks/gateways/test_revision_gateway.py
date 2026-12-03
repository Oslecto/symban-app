import pytest
from django.db import IntegrityError

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.playbooks._playbook_helpers import stored_boards
from apps.playbooks.domain.entities import Document, Subject
from apps.playbooks.domain.exceptions import PlaybookChanged
from apps.playbooks.gateways import revision_gateway
from apps.workspaces.factories import UserFactory


def _playbook() -> Subject:
    """The playbook of a new board (K57)."""
    board = BoardFactory.create()
    return Subject(board.workspace_id, board.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestRevisionGateway:
    def test_insert_then_read_back_the_newest_with_its_author(self) -> None:
        subject = _playbook()
        person = UserFactory.create(first_name="Ana", last_name="Lima")
        revision_gateway.insert(subject, 1, "v1", Actor.person(person.pk))
        agent = AgentFactory.create(name="Kanban CEO", color="indigo")

        revision_gateway.insert(subject, 2, "v2", Actor.agent(agent.pk), reverted_from_version=1)

        newest = revision_gateway.latest(subject)
        assert newest is not None
        assert (newest.version, newest.content, newest.reverted_from_version) == (2, "v2", 1)
        assert (newest.author.kind, newest.author.id, newest.author.name) == (
            "agent",
            agent.pk,
            "Kanban CEO",
        )
        first = revision_gateway.get(subject, 1)
        assert first is not None
        assert (first.author.kind, first.author.name) == ("person", "Ana Lima")
        assert revision_gateway.latest_version(subject) == 2

    def test_stores_the_board(self) -> None:
        subject = _playbook()

        revision_gateway.insert(subject, 1, "v1", Actor.person(UserFactory.create().pk))

        assert stored_boards(subject.workspace_id) == [subject.board_id]

    def test_the_keep_running_instruction_has_its_own_versions(self) -> None:
        # K438: the board's instruction and its playbook are two documents,
        # each numbered from 1, neither read as the other.
        playbook = _playbook()
        instruction = Subject(
            playbook.workspace_id, playbook.board_id, document=Document.KEEP_RUNNING
        )
        person = Actor.person(UserFactory.create().pk)
        revision_gateway.insert(playbook, 1, "rules", person)

        revision_gateway.insert(instruction, 1, "restart daily", person)
        revision_gateway.insert(instruction, 2, "restart daily, use Sonnet", person)

        newest = revision_gateway.latest(instruction)
        rules = revision_gateway.latest(playbook)
        assert newest is not None and rules is not None
        assert (newest.version, newest.content) == (2, "restart daily, use Sonnet")
        assert (rules.version, rules.content) == (1, "rules")
        assert [r.version for r in revision_gateway.list_newest(playbook, 10)] == [1]

    def test_each_person_has_their_own_instruction(self) -> None:
        # K438.2: a person's layer is apart from the board's and from anyone else's.
        playbook = _playbook()
        ws, board = playbook.workspace_id, playbook.board_id
        ana, bia = UserFactory.create(), UserFactory.create()
        board_layer = Subject(ws, board, document=Document.KEEP_RUNNING)
        anas = Subject(ws, board, document=Document.KEEP_RUNNING, person_id=ana.pk)
        bias = Subject(ws, board, document=Document.KEEP_RUNNING, person_id=bia.pk)
        revision_gateway.insert(board_layer, 1, "board", Actor.person(ana.pk))

        revision_gateway.insert(anas, 1, "ana's", Actor.person(ana.pk))

        mine = revision_gateway.latest(anas)
        assert mine is not None and mine.content == "ana's"
        assert revision_gateway.latest(bias) is None
        latest_board = revision_gateway.latest(board_layer)
        assert latest_board is not None and latest_board.content == "board"
        assert [r.version for r in revision_gateway.list_newest(board_layer, 10)] == [1]

    def test_each_board_has_its_own_playbook(self) -> None:
        first = _playbook()
        second = Subject(
            first.workspace_id, BoardFactory.create(workspace_id=first.workspace_id).id
        )
        person = Actor.person(UserFactory.create().pk)
        revision_gateway.insert(first, 1, "first board", person)

        assert revision_gateway.latest(second) is None
        revision_gateway.insert(second, 1, "second board", person)
        assert [r.content for r in revision_gateway.list_newest(first, 10)] == ["first board"]
        assert [r.content for r in revision_gateway.list_newest(second, 10)] == ["second board"]

    def test_a_taken_version_is_a_conflict_and_saves_nothing(self) -> None:
        subject = _playbook()
        person = Actor.person(UserFactory.create().pk)
        revision_gateway.insert(subject, 1, "first", person)

        with pytest.raises(PlaybookChanged) as error:
            revision_gateway.insert(subject, 1, "second", person)

        assert (error.value.base_version, error.value.current_version) == (0, 1)
        assert [r.content for r in revision_gateway.list_newest(subject, 10)] == ["first"]

    def test_an_integrity_error_that_is_not_a_taken_version_propagates(self) -> None:
        subject = _playbook()
        person = Actor.person(UserFactory.create().pk)

        # A revert to a version that is not older breaks a check constraint.
        with pytest.raises(IntegrityError):
            revision_gateway.insert(subject, 1, "x", person, reverted_from_version=1)

    def test_a_deleted_author_stays_as_deleted(self) -> None:
        subject = _playbook()
        person = UserFactory.create()
        revision_gateway.insert(subject, 1, "x", Actor.person(person.pk))
        person.delete()

        newest = revision_gateway.latest(subject)

        assert newest is not None
        assert (newest.author.kind, newest.author.id, newest.author.name) == (
            "person",
            None,
            "Deleted person",
        )

    def test_lists_newest_first_below_a_version(self) -> None:
        subject = _playbook()
        person = Actor.person(UserFactory.create().pk)
        for version in (1, 2, 3, 4):
            revision_gateway.insert(subject, version, f"v{version}", person)

        assert [r.version for r in revision_gateway.list_newest(subject, 2)] == [4, 3]
        assert [r.version for r in revision_gateway.list_newest(subject, 9, 3)] == [2, 1]

    def test_each_workspace_and_each_role_has_its_own_versions(self) -> None:
        mine = _playbook()
        theirs = _playbook()
        agent = AgentFactory.create(workspace_id=mine.workspace_id)
        role = Subject(mine.workspace_id, agent.board_id, agent.pk)
        person = Actor.person(UserFactory.create().pk)
        revision_gateway.insert(mine, 1, "my playbook", person)
        revision_gateway.insert(role, 1, "my agent's role", person)

        assert revision_gateway.latest(theirs) is None
        assert revision_gateway.latest_version(theirs) == 0
        assert revision_gateway.get(theirs, 1) is None
        assert revision_gateway.list_newest(theirs, 10) == []
        # The role, read through another workspace, is not there either.
        assert (
            revision_gateway.latest(Subject(theirs.workspace_id, theirs.board_id, agent.pk)) is None
        )
        assert [r.content for r in revision_gateway.list_newest(mine, 10)] == ["my playbook"]
        assert [r.content for r in revision_gateway.list_newest(role, 10)] == ["my agent's role"]
