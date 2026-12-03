import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, keep_it_running
from apps.playbooks.domain.entities import Document
from apps.playbooks.usecases import update_playbook
from apps.workspaces.factories import UserFactory, WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestKeepItRunning:
    def test_names_the_board_and_its_active_agents_with_their_ids(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        other = create_board.execute(workspace.id, BoardData(name="Bills"))
        sdr = AgentFactory.create(board=board, name="SDR")
        coordinator = AgentFactory.create(board=board, name="Coordinator")
        AgentFactory.create(board=other, name="Triage")
        AgentFactory.create(board=board, name="Old", archived_at=timezone.now())

        request = keep_it_running.execute(workspace.id, board.id).text

        assert request.startswith(f'Keep my Symban board "Sales" (board {board.id}) running')
        assert request.endswith(
            f"\nAgents of board {board.id}: Coordinator (id {coordinator.id}), SDR (id {sdr.id})."
        )

    def test_hides_a_board_of_another_workspace(self) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))

        with pytest.raises(BoardNotFound):
            keep_it_running.execute(WorkspaceFactory.create().id, theirs.id)

    def test_without_an_instruction_it_is_the_default_alone(self) -> None:
        # K438: nothing customized, nothing changes.
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        update_playbook.execute(workspace.id, "rules", actor=a_person(), board_id=board.id)

        result = keep_it_running.execute(workspace.id, board.id)

        assert result.instruction is None
        assert result.text == result.default
        assert result.text.endswith(f"create_agent with board_id {board.id}).")

    def test_the_board_instruction_follows_the_default(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        update_playbook.execute(
            workspace.id,
            "Restart the session every day.",
            actor=a_person(),
            board_id=board.id,
            document=Document.KEEP_RUNNING,
        )

        result = keep_it_running.execute(workspace.id, board.id)

        assert result.instruction is not None
        assert (result.instruction.version, result.instruction.content) == (
            1,
            "Restart the session every day.",
        )
        assert result.text == (
            f"{result.default}\n\nThis board's own instruction (where it differs from the "
            "above, it wins):\nRestart the session every day."
        )

    def test_my_instruction_comes_after_the_board_and_only_for_me(self) -> None:
        # K438.2: the person's own layer, last; nobody else's message has it.
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        ana, bia = UserFactory.create(), UserFactory.create()
        update_playbook.execute(
            workspace.id,
            "Use Sonnet.",
            actor=a_person(),
            board_id=board.id,
            document=Document.KEEP_RUNNING,
        )
        update_playbook.execute(
            workspace.id,
            "I use Claude Desktop.",
            actor=Actor.person(ana.pk),
            board_id=board.id,
            document=Document.KEEP_RUNNING,
            person_id=ana.pk,
        )

        anas = keep_it_running.execute(workspace.id, board.id, person_id=ana.pk)
        bias = keep_it_running.execute(workspace.id, board.id, person_id=bia.pk)

        assert anas.mine is not None and anas.mine.content == "I use Claude Desktop."
        assert anas.text.endswith(
            "Use Sonnet.\n\nMy own instruction (where it differs from the above, it wins):\n"
            "I use Claude Desktop."
        )
        assert bias.mine is None
        assert "Claude Desktop" not in bias.text
        assert bias.text.endswith("Use Sonnet.")
