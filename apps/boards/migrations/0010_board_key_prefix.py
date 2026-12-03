from django.db import migrations, models


class Migration(migrations.Migration):
    """K68, schema: a board's card key prefix and task counter, and the
    (id, board) unique key the task's composite foreign key points at.

    Existing boards get the placeholder prefix "T" here; tasks 0010 gives
    each its real one, once, together with its tasks' keys.
    """

    dependencies = [
        ("boards", "0009_board_id_workspace_unique"),
    ]

    operations = [
        migrations.AddField(
            model_name="board",
            name="key_prefix",
            field=models.CharField(default="T", max_length=5),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="board",
            name="next_task_number",
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.AddConstraint(
            model_name="board",
            constraint=models.CheckConstraint(
                condition=models.Q(key_prefix__regex="^[A-Z]{1,5}$"),
                name="board_key_prefix_is_1_to_5_letters",
            ),
        ),
        migrations.AddConstraint(
            model_name="column",
            constraint=models.UniqueConstraint(
                fields=("id", "board"), name="unique_column_id_board"
            ),
        ),
    ]
