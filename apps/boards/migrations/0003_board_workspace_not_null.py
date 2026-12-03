from django.db import migrations, models
import django.db.models.deletion


# Dropping the global unique on Board.name is one-way on purpose. Once boards
# are scoped, two workspaces may each have a "Backlog"; recreating the global
# unique index on rollback would fail with IntegrityError on exactly the data
# this migration allows. So the database side of that step has a no-op
# reverse, while the state side still records unique=True -> False.
#
# Consequence of a rollback: board names stay non-unique in the database, so
# code from before this migration no longer gets BoardNameAlreadyTaken from
# the DB. Forward again is safe: the schema editor finds no global unique to
# drop and moves on.


def drop_global_unique_name(apps, schema_editor):
    Board = apps.get_model("boards", "Board")
    old_field = Board._meta.get_field("name")
    new_field = models.CharField(max_length=80)
    new_field.set_attributes_from_name("name")
    schema_editor.alter_field(Board, old_field, new_field)


class Migration(migrations.Migration):

    dependencies = [
        ("boards", "0002_board_workspace_backfill"),
    ]

    operations = [
        migrations.AlterField(
            model_name="board",
            name="workspace",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="boards",
                to="workspaces.workspace",
            ),
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="board",
                    name="name",
                    field=models.CharField(max_length=80),
                ),
            ],
            database_operations=[
                migrations.RunPython(drop_global_unique_name, migrations.RunPython.noop),
            ],
        ),
        migrations.AddConstraint(
            model_name="board",
            constraint=models.UniqueConstraint(
                fields=("workspace", "name"), name="unique_board_name_per_workspace"
            ),
        ),
    ]
