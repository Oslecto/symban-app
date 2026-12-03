import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """K68, step 3 of 3: every task has a board and a key, unique per board,
    and the database checks that the task's board is its column's.

    The check is a composite foreign key, raw SQL because Django has none
    (the agents 0012 pattern); it points at columns' unique (id, board_id).
    Not deferrable: a move only changes the column within the board.
    """

    dependencies = [
        ("boards", "0010_board_key_prefix"),
        ("tasks", "0010_task_key_backfill"),
    ]

    operations = [
        migrations.AlterField(
            model_name="task",
            name="board",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="tasks",
                to="boards.board",
            ),
        ),
        migrations.AlterField(
            model_name="task",
            name="key",
            field=models.CharField(max_length=40),
        ),
        migrations.AddConstraint(
            model_name="task",
            constraint=models.UniqueConstraint(
                fields=("board", "key"), name="unique_task_key_per_board"
            ),
        ),
        migrations.RunSQL(
            sql=(
                "ALTER TABLE tasks_task ADD CONSTRAINT task_board_is_its_columns "
                "FOREIGN KEY (column_id, board_id) "
                "REFERENCES boards_column (id, board_id)"
            ),
            reverse_sql="ALTER TABLE tasks_task DROP CONSTRAINT task_board_is_its_columns",
        ),
    ]
