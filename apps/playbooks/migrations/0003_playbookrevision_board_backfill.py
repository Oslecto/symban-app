import importlib
from typing import Any

from django.db import migrations

# One rule for the oldest board, kept in agents 0010 (a module name that
# starts with a digit cannot be imported with `import`).
agents_backfill = importlib.import_module("apps.agents.migrations.0010_agent_board_backfill")


def place_revisions(apps: Any, schema_editor: Any) -> None:
    # Only versions still without a board: a second run changes nothing.
    rows = apps.get_model("playbooks", "PlaybookRevision").objects.filter(board__isnull=True)
    for row in rows.select_related("agent"):
        if row.agent is not None:
            row.board_id = row.agent.board_id  # a role goes with its agent
        else:
            row.board_id = agents_backfill.oldest_board_id(apps, row.workspace_id)
        row.save(update_fields=["board"])


class Migration(migrations.Migration):
    """K57.1, step 2 of 3: the playbook's versions go to the workspace's
    oldest board (the board 1 in production), each role to its agent's
    board. Backwards there is nothing to undo: 0002's rollback drops the
    column."""

    dependencies = [
        ("agents", "0011_agent_board_not_null"),
        ("playbooks", "0002_playbookrevision_board"),
    ]

    operations = [migrations.RunPython(place_revisions, migrations.RunPython.noop)]
