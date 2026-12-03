"""Test helper: attachments stored through the real use case (K85)."""

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.tasks.domain.attachments import MCP_MAX_BYTES, AttachmentInfo
from apps.tasks.models import Task
from apps.tasks.usecases import add_attachment

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 32
# K311: an MP4 (ftyp, brand isom) and an MP3 (ID3 tag), with distinct bytes
# after the signature so a ranged read shows which ones it returned.
MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + bytes(range(256)) * 4
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + bytes(range(256)) * 4


def workspace_of(task: Task) -> int:
    return task.column.board.workspace_id


def board_agent(task: Task) -> Actor:
    """A new agent of the task's board, the one that may write on it (K57.4)."""
    agent = AgentFactory.create(workspace_id=workspace_of(task), board=task.column.board)
    return Actor.agent(agent.id)


def attach(
    task: Task, name: str = "shot.png", content: bytes = PNG, actor: Actor | None = None
) -> AttachmentInfo:
    return add_attachment.execute(
        workspace_of(task),
        task.id,
        name,
        content,
        limit=MCP_MAX_BYTES,
        actor=actor or board_agent(task),
    )
