import django.db.models.deletion
import django.db.models.functions.text
from django.db import migrations, models


class Migration(migrations.Migration):
    """K57.1, step 3 of 3: every agent has a board; names unique per board.
    The per-workspace name rule stays until K57.3 (see Agent.Meta)."""

    dependencies = [
        ("agents", "0010_agent_board_backfill"),
    ]

    operations = [
        migrations.AlterField(
            model_name="agent",
            name="board",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="agents",
                to="boards.board",
            ),
        ),
        migrations.AddConstraint(
            model_name="agent",
            constraint=models.UniqueConstraint(
                models.F("board"),
                django.db.models.functions.text.Lower("name"),
                name="unique_agent_name_ci_per_board",
            ),
        ),
    ]
