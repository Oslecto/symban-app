import re
import unicodedata

from django.db import migrations

# A frozen copy of apps.boards.domain.key_prefix.default_key_prefix: a
# migration must not change when the app code does.
FALLBACK_KEY_PREFIX = "T"


def _default_key_prefix(board_name):
    plain = unicodedata.normalize("NFKD", board_name).upper()
    return next((char for char in plain if "A" <= char <= "Z"), FALLBACK_KEY_PREFIX)


def _title_keys(tasks, prefix):
    """The keys titles already carry ("K52 — ...", "K54.1 — ..."), by task
    id. When two titles claim one key, the oldest task keeps it."""
    pattern = re.compile(rf"^(?P<key>{prefix}(?P<number>[1-9]\d*)(?:\.[1-9]\d*)?) — ")
    keys = {}
    for task in sorted(tasks, key=lambda task: (task.created_at, task.pk)):
        match = pattern.match(task.title)
        if match and match["key"] not in keys.values():
            keys[task.pk] = match["key"]
    return keys


def _number(key, prefix):
    return int(key[len(prefix) :].split(".")[0])


def _next_child_numbers(keys):
    """For each key with "<key>.<m>" children, the m after the highest."""
    highest = {}
    for key in keys:
        if "." in key:
            parent, child = key.rsplit(".", 1)
            highest[parent] = max(highest.get(parent, 0), int(child))
    return {parent: child + 1 for parent, child in highest.items()}


def backfill_keys(apps, schema_editor):
    """K68, step 2 of 3, once per board: the board's prefix (the first
    letter of its name: "Kanban IA" → K, "Segurança — Mercos Web" → S),
    each task's board and key, and both counters. No title changes.

    A task whose title starts with "<prefix><n> — " or "<prefix><n>.<m> — "
    keeps that key; every other task gets a new number after the highest
    one read, in id order. A board whose tasks already have keys is left
    as it is, so running it again changes nothing.
    """
    Board = apps.get_model("boards", "Board")
    Task = apps.get_model("tasks", "Task")
    for board in Board.objects.order_by("pk"):
        tasks = list(Task.objects.filter(column__board_id=board.pk).order_by("pk"))
        if any(task.key is not None for task in tasks):
            continue
        prefix = _default_key_prefix(board.name)
        keys = _title_keys(tasks, prefix)
        number = max((_number(key, prefix) for key in keys.values()), default=0)
        for task in tasks:
            if task.pk not in keys:
                number += 1
                keys[task.pk] = f"{prefix}{number}"
        children = _next_child_numbers(keys.values())
        for task in tasks:
            task.board_id = board.pk
            task.key = keys[task.pk]
            task.next_child_number = children.get(task.key, 1)
        Task.objects.bulk_update(tasks, ["board", "key", "next_child_number"])
        board.key_prefix = prefix
        board.next_task_number = number + 1
        board.save(update_fields=["key_prefix", "next_task_number"])


class Migration(migrations.Migration):
    """Going back is a no-op: tasks 0009 and boards 0010, unapplied next,
    drop the columns this fills."""

    dependencies = [
        ("tasks", "0009_task_key"),
    ]

    operations = [
        migrations.RunPython(backfill_keys, migrations.RunPython.noop),
    ]
