import django.db.models.functions.text
from django.db import migrations, models


class Migration(migrations.Migration):
    """K57.3: an agent's name is unique per board only (two boards may each
    have their "Claude"), and the database checks that an agent's board is
    a board of the agent's workspace.

    The check is a composite foreign key, raw SQL because Django has none;
    it points at boards' unique (id, workspace_id). Not deferrable: an agent
    is always written with its board already there. Both steps are
    reversible; going back fails only if two agents of a workspace already
    share a name, which the old rule forbade.
    """

    dependencies = [
        ("agents", "0011_agent_board_not_null"),
        ("boards", "0009_board_id_workspace_unique"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="agent",
            name="unique_agent_name_ci_per_workspace",
        ),
        migrations.RunSQL(
            sql=(
                "ALTER TABLE agents_agent ADD CONSTRAINT agent_board_in_its_workspace "
                "FOREIGN KEY (board_id, workspace_id) "
                "REFERENCES boards_board (id, workspace_id)"
            ),
            reverse_sql="ALTER TABLE agents_agent DROP CONSTRAINT agent_board_in_its_workspace",
        ),
    ]
