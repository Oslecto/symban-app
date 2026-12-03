"""Test helper: the playbook revisions as stored, to assert on."""

from apps.playbooks.models import PlaybookRevision

# (version, content, actor_kind, actor id, reverted_from_version)
Row = tuple[int, str, str, int | None, int | None]


def stored(
    workspace_id: int,
    agent_id: int | None = None,
    document: str = "playbook",
    person_id: int | None = None,
) -> list[Row]:
    rows = PlaybookRevision.objects.filter(
        workspace_id=workspace_id, document=document, person_id=person_id
    )
    rows = rows.filter(agent__isnull=True) if agent_id is None else rows.filter(agent_id=agent_id)
    return [
        (
            row.version,
            row.content,
            row.actor_kind,
            row.actor_agent_id if row.actor_kind == "agent" else row.actor_person_id,
            row.reverted_from_version,
        )
        for row in rows.order_by("version")
    ]


def revision_count() -> int:
    """Every stored version: proves a refused call left none behind."""
    return PlaybookRevision.objects.count()


def stored_boards(workspace_id: int, agent_id: int | None = None) -> list[int]:
    """The board of each stored version, oldest version first (K57.1)."""
    rows = PlaybookRevision.objects.filter(workspace_id=workspace_id)
    rows = rows.filter(agent__isnull=True) if agent_id is None else rows.filter(agent_id=agent_id)
    return list(rows.order_by("version").values_list("board_id", flat=True))
