"""K438: the board's "Keep it running" instruction is a document of its own,
kept like the playbook: versions, history, changes, revert and the MCP
replay, through the playbook use cases with document=KEEP_RUNNING."""

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.playbooks._playbook_helpers import stored
from apps.playbooks.domain.entities import Document
from apps.playbooks.domain.exceptions import ContentTooLong
from apps.playbooks.usecases import (
    get_playbook,
    get_playbook_change,
    list_playbook_revisions,
    revert_playbook,
    update_playbook,
)
from apps.workspaces.factories import UserFactory, a_person

KEEP = Document.KEEP_RUNNING


@pytest.mark.integration
@pytest.mark.django_db
class TestKeepRunningDocument:
    def test_saving_the_instruction_leaves_the_playbook_alone(self) -> None:
        board = BoardFactory.create()
        ws = board.workspace_id
        update_playbook.execute(ws, "rules", actor=a_person(), board_id=board.id)

        result = update_playbook.execute(
            ws, "restart daily", actor=a_person(), board_id=board.id, document=KEEP
        )

        assert (result.version, result.changed) == (1, True)
        instruction = get_playbook.execute(ws, board_id=board.id, document=KEEP)
        playbook = get_playbook.execute(ws, board_id=board.id)
        assert instruction is not None and playbook is not None
        assert instruction.content == "restart daily"
        assert (playbook.version, playbook.content) == (1, "rules")
        assert [row[1] for row in stored(ws, document="keep_running")] == ["restart daily"]

    def test_history_change_and_revert_stay_on_the_instruction(self) -> None:
        board = BoardFactory.create()
        ws = board.workspace_id
        update_playbook.execute(ws, "rules", actor=a_person(), board_id=board.id)
        for text in ("restart daily", "use Sonnet"):
            update_playbook.execute(ws, text, actor=a_person(), board_id=board.id, document=KEEP)

        history = list_playbook_revisions.execute(ws, board_id=board.id, document=KEEP)
        change = get_playbook_change.execute(ws, 2, board_id=board.id, document=KEEP)
        result = revert_playbook.execute(ws, 1, actor=a_person(), board_id=board.id, document=KEEP)

        assert [summary.version for summary in history] == [2, 1]
        assert change.revision.content == "use Sonnet"
        assert (result.version, result.reverted_from_version) == (3, 1)
        current = get_playbook.execute(ws, board_id=board.id, document=KEEP)
        assert current is not None and current.content == "restart daily"
        assert [s.version for s in list_playbook_revisions.execute(ws, board_id=board.id)] == [1]

    def test_reset_to_default_is_an_empty_version(self) -> None:
        board = BoardFactory.create()
        ws = board.workspace_id
        update_playbook.execute(
            ws, "restart daily", actor=a_person(), board_id=board.id, document=KEEP
        )

        result = update_playbook.execute(
            ws, "", base_version=1, actor=a_person(), board_id=board.id, document=KEEP
        )

        assert (result.version, result.changed) == (2, True)
        assert [row[:2] for row in stored(ws, document="keep_running")] == [
            (1, "restart daily"),
            (2, ""),
        ]

    def test_the_instruction_has_its_own_length_limit(self) -> None:
        board = BoardFactory.create()

        with pytest.raises(ContentTooLong, match="Instruction must be at most 5000"):
            update_playbook.execute(
                board.workspace_id, "x" * 5_001, actor=a_person(), board_id=board.id, document=KEEP
            )

    def test_replay_saves_the_instruction_once(self) -> None:
        agent = AgentFactory.create()
        ws, board_id = agent.workspace_id, agent.board_id
        event = agent_event(agent.id, "keep-1")

        first = update_playbook.execute(
            ws,
            "restart daily",
            actor=Actor.agent(agent.id),
            event=event,
            board_id=board_id,
            document=KEEP,
        )
        again = update_playbook.execute(
            ws,
            "restart daily",
            actor=Actor.agent(agent.id),
            event=event,
            board_id=board_id,
            document=KEEP,
        )

        assert again == first
        assert [row[:2] for row in stored(ws, document="keep_running")] == [(1, "restart daily")]


@pytest.mark.integration
@pytest.mark.django_db
class TestMyKeepRunningInstruction:
    """K438.2: each person's own instruction for the board."""

    def test_mine_is_apart_from_the_board_and_from_anyone_else(self) -> None:
        board = BoardFactory.create()
        ws = board.workspace_id
        ana, bia = UserFactory.create(), UserFactory.create()
        update_playbook.execute(ws, "board", actor=a_person(), board_id=board.id, document=KEEP)

        result = update_playbook.execute(
            ws,
            "ana's",
            actor=Actor.person(ana.pk),
            board_id=board.id,
            document=KEEP,
            person_id=ana.pk,
        )

        assert (result.version, result.changed) == (1, True)
        mine = get_playbook.execute(ws, board_id=board.id, document=KEEP, person_id=ana.pk)
        assert mine is not None and mine.content == "ana's"
        assert get_playbook.execute(ws, board_id=board.id, document=KEEP, person_id=bia.pk) is None
        board_layer = get_playbook.execute(ws, board_id=board.id, document=KEEP)
        assert board_layer is not None and board_layer.content == "board"
        assert (
            list_playbook_revisions.execute(ws, board_id=board.id, document=KEEP, person_id=bia.pk)
            == []
        )

    def test_history_change_and_revert_of_mine(self) -> None:
        board = BoardFactory.create()
        ws, ana = board.workspace_id, UserFactory.create()
        me_board = board.id
        for text in ("Mac", "Desktop"):
            update_playbook.execute(
                ws,
                text,
                actor=Actor.person(ana.pk),
                board_id=me_board,
                document=KEEP,
                person_id=ana.pk,
            )

        history = list_playbook_revisions.execute(
            ws, board_id=me_board, document=KEEP, person_id=ana.pk
        )
        change = get_playbook_change.execute(
            ws, 2, board_id=me_board, document=KEEP, person_id=ana.pk
        )
        result = revert_playbook.execute(
            ws, 1, actor=Actor.person(ana.pk), board_id=me_board, document=KEEP, person_id=ana.pk
        )

        assert [summary.version for summary in history] == [2, 1]
        assert change.revision.content == "Desktop"
        assert (result.version, result.reverted_from_version) == (3, 1)
        assert [row[1] for row in stored(ws, document="keep_running", person_id=ana.pk)] == [
            "Mac",
            "Desktop",
            "Mac",
        ]

    def test_replay_saves_mine_once(self) -> None:
        agent = AgentFactory.create()
        ws, ana = agent.workspace_id, UserFactory.create()
        me_board = agent.board_id
        event = agent_event(agent.id, "mine-1")

        first = update_playbook.execute(
            ws,
            "Mac",
            actor=Actor.agent(agent.id),
            event=event,
            board_id=me_board,
            document=KEEP,
            person_id=ana.pk,
        )
        again = update_playbook.execute(
            ws,
            "Mac",
            actor=Actor.agent(agent.id),
            event=event,
            board_id=me_board,
            document=KEEP,
            person_id=ana.pk,
        )

        assert again == first
        assert [row[:2] for row in stored(ws, document="keep_running", person_id=ana.pk)] == [
            (1, "Mac")
        ]
