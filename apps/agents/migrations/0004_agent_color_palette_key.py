"""Store an agent's color as a palette key ("indigo") instead of a hex.

Requested by Kanban Design: the hex belongs to the --agent-* tokens in
core/static/css/tokens.css, so agents and the UI agree on eight names. Each
stored value moves to the nearest key by RGB distance; the reverse moves each
key to the nearest color of the hex palette create_agent accepted before, so
rolled-back code can still validate it. Both tables are frozen copies: a
migration must keep meaning what it meant when it was written.
"""

from django.db import migrations

KEY_TO_HEX = {
    "orange": "#c2410c",
    "blue": "#0369a1",
    "violet": "#7c3aed",
    "green": "#047857",
    "indigo": "#4338ca",
    "olive": "#4d7c0f",
    "pink": "#be185d",
    "slate": "#475569",
}

OLD_PALETTE = (
    "#4338ca",
    "#7c3aed",
    "#be185d",
    "#0f766e",
    "#0369a1",
    "#a21caf",
    "#1d4ed8",
    "#475569",
)


def _rgb(hex_color):
    return tuple(int(hex_color[i : i + 2], 16) for i in (1, 3, 5))


def _distance(a, b):
    return sum((x - y) ** 2 for x, y in zip(_rgb(a), _rgb(b), strict=True))


def _to_key(color):
    # A value that is already a key was migrated by an earlier run.
    if color in KEY_TO_HEX:
        return color
    return min(KEY_TO_HEX, key=lambda key: _distance(color.lower(), KEY_TO_HEX[key]))


def _to_hex(color):
    if color not in KEY_TO_HEX:
        return color
    return min(OLD_PALETTE, key=lambda old: _distance(KEY_TO_HEX[color], old))


def _convert(apps, convert):
    Agent = apps.get_model("agents", "Agent")
    for color in Agent.objects.values_list("color", flat=True).distinct():
        Agent.objects.filter(color=color).update(color=convert(color))


def hex_to_key(apps, schema_editor):
    _convert(apps, _to_key)


def key_to_hex(apps, schema_editor):
    _convert(apps, _to_hex)


class Migration(migrations.Migration):
    dependencies = [
        ("agents", "0003_processedevent"),
    ]

    operations = [
        migrations.RunPython(hex_to_key, key_to_hex),
    ]
