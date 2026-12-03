from typing import Any

from django.db import migrations


def oldest_board_id(apps: Any, workspace_id: int) -> int:
    """The workspace's oldest board: where whatever has no single board of
    its own goes (K57). Shared with playbooks 0003. A workspace that holds
    agents or a playbook but no board stops the migration, before anything
    is written (K57.1, approval on the card): there is nowhere to put them.
    """
    board_id: int | None = (
        apps.get_model("boards", "Board")
        .objects.filter(workspace_id=workspace_id)
        .order_by("created_at", "id")
        .values_list("id", flat=True)
        .first()
    )
    if board_id is None:
        raise RuntimeError(
            f"Workspace {workspace_id} has no board but holds agents or a playbook: "
            "create a board in it before migrating (K57.1)."
        )
    return board_id


def boards_used_by(apps: Any, agent_id: int) -> set[int]:
    """The boards where the agent is assigned or has timeline entries."""
    Task = apps.get_model("tasks", "Task")
    assigned = Task.objects.filter(assignees__agent_id=agent_id)
    acted = Task.objects.filter(activities__actor_agent_id=agent_id)
    return set(assigned.values_list("column__board_id", flat=True)) | set(
        acted.values_list("column__board_id", flat=True)
    )


def place_agents(apps: Any, schema_editor: Any) -> None:
    # Only agents still without a board: a second run changes nothing.
    for agent in apps.get_model("agents", "Agent").objects.filter(board__isnull=True):
        used = boards_used_by(apps, agent.pk)
        agent.board_id = used.pop() if len(used) == 1 else oldest_board_id(apps, agent.workspace_id)
        agent.save(update_fields=["board"])


class Migration(migrations.Migration):
    """K57.1, step 2 of 3: put every agent on a board. Its own migration:
    Postgres refuses the NOT NULL of 0011 in the transaction that wrote the
    rows (pending deferred FK checks). Backwards there is nothing to undo:
    0009's rollback drops the column."""

    dependencies = [
        ("agents", "0009_agent_board"),
        ("tasks", "0008_task_archived_with"),
    ]

    operations = [migrations.RunPython(place_agents, migrations.RunPython.noop)]
