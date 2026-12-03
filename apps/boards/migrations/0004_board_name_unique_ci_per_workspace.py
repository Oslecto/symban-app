from collections import defaultdict

from django.db import migrations, models
from django.db.models.functions import Lower

# Board names become unique per workspace ignoring case.
#
# Forward: legacy boards were unique globally but case-sensitively, and 0002
# moved them all into one "Default workspace", so "Backlog" and "backlog" may
# already share a workspace. Before adding the index, every case variant but
# the oldest gets a " (n)" suffix; otherwise the deploy dies on IntegrityError.
#
# Reverse: drops the case-insensitive index and restores the case-sensitive
# per-workspace one. Data valid ignoring case is valid with case, so the
# reverse cannot fail, and it never recreates the global unique on name (see
# 0003). Renamed boards keep their suffix: undoing the rename could not be
# told apart from a name a person typed later.

NAME_MAX_LENGTH = 80


def _suffixed(name, number):
    suffix = f" ({number})"
    return name[: NAME_MAX_LENGTH - len(suffix)] + suffix


def rename_case_variants(apps, schema_editor):
    Board = apps.get_model("boards", "Board")
    taken = defaultdict(set)
    groups = defaultdict(list)
    for board in Board.objects.annotate(key=Lower("name")).order_by("pk"):
        taken[board.workspace_id].add(board.key)
        groups[(board.workspace_id, board.key)].append(board)
    for (workspace_id, _), variants in groups.items():
        number = 2
        for board in variants[1:]:
            while _suffixed(board.name, number).lower() in taken[workspace_id]:
                number += 1
            board.name = _suffixed(board.name, number)
            taken[workspace_id].add(board.name.lower())
            board.save(update_fields=["name"])


class Migration(migrations.Migration):

    dependencies = [
        ("boards", "0003_board_workspace_not_null"),
        ("workspaces", "0001_initial"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="board",
            name="unique_board_name_per_workspace",
        ),
        migrations.RunPython(rename_case_variants, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="board",
            constraint=models.UniqueConstraint(
                models.F("workspace"),
                Lower("name"),
                name="unique_board_name_ci_per_workspace",
            ),
        ),
    ]
