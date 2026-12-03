"""Architecture barrier (K281): a NOT NULL column added to an existing table
needs a database default.

Django turns `AddField(default=...)` into `ADD COLUMN ... DEFAULT x NOT NULL`
followed by `DROP DEFAULT`. During a deploy the previous release keeps serving
requests after `migrate` ran, and its INSERTs do not name the new column, so
they fail with "null value in column violates not-null constraint" (5xx). With
`db_default` the column keeps its default in the database.

The check reads the migration files and the final migrated state, so a later
migration that sets `db_default` (as `tasks.0024` does for `tasks.0023`) makes
the field pass: what the previous release meets is the state after `migrate`.
"""

from collections.abc import Iterable

import pytest
from django.db import migrations, models
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.state import ProjectState
from django.db.models.fields import NOT_PROVIDED

# Last migration of each app before the rule existed (K281). Only migrations
# after these are checked; an app missing from the map is checked from 0001.
BASELINE = {
    "accounts": 4,
    "agents": 17,
    "analytics": 5,
    "boards": 12,
    "dispatches": 2,
    "integrations": 6,
    "oauth": 1,
    "playbooks": 4,
    "tasks": 22,
    "workspaces": 11,
}

HOW_TO_FIX = (
    "{app}.{migration} adds the NOT NULL column {model}.{field} without db_default. "
    "The previous release still runs during the deploy and its INSERTs fail. "
    "Give the model field db_default= (as in apps/workspaces/models.py, e.g. "
    "`models.BooleanField(default=False, db_default=False)`) or make it null=True, "
    "and run makemigrations."
)


def _number(migration_name: str) -> int:
    return int(migration_name.split("_", 1)[0])


def _created_models(migration: migrations.Migration) -> set[str]:
    return {
        op.name.lower() for op in migration.operations if isinstance(op, migrations.CreateModel)
    }


def _needs_db_default(field: models.Field) -> bool:
    if field.null or field.primary_key or field.many_to_many:
        return False
    return field.db_default is NOT_PROVIDED


def violations(checked: Iterable[migrations.Migration], final_state: ProjectState) -> list[str]:
    """One message per AddField whose column ends up NOT NULL without db_default."""
    found = []
    for migration in checked:
        created = _created_models(migration)
        for op in migration.operations:
            if not isinstance(op, migrations.AddField) or op.model_name_lower in created:
                continue
            model = final_state.models.get((migration.app_label, op.model_name_lower))
            if model is None or op.name not in model.fields:
                continue  # removed later: no column left to break
            if _needs_db_default(model.fields[op.name]):
                found.append(
                    HOW_TO_FIX.format(
                        app=migration.app_label,
                        migration=migration.name,
                        model=op.model_name_lower,
                        field=op.name,
                    )
                )
    return found


def _project_migrations_after_baseline(loader: MigrationLoader) -> list[migrations.Migration]:
    return [
        migration
        for (app, name), migration in sorted(loader.disk_migrations.items())
        if migration.__module__.startswith("apps.") and _number(name) > BASELINE.get(app, 0)
    ]


@pytest.mark.integration
class TestNotNullColumnsHaveDbDefault:
    def test_project_migrations(self) -> None:
        loader = MigrationLoader(None, ignore_no_migrations=True)

        assert violations(_project_migrations_after_baseline(loader), loader.project_state()) == []

    def test_checks_the_migrations_since_the_approval_options(self) -> None:
        loader = MigrationLoader(None, ignore_no_migrations=True)

        names = {(m.app_label, m.name) for m in _project_migrations_after_baseline(loader)}

        # tasks.0023 is the migration that broke a deploy (K269.1): it must stay in scope.
        assert ("tasks", "0023_approval_options") in names
        assert ("tasks", "0022_task_field_value") not in names


def _state_with(**fields: models.Field) -> ProjectState:
    state = ProjectState()
    migrations.CreateModel(
        "Thing", [("id", models.AutoField(primary_key=True)), *fields.items()]
    ).state_forwards("app", state)
    return state


def _migration(*operations: migrations.operations.base.Operation) -> migrations.Migration:
    # Operations are a class attribute, as in a migration file.
    cls = type("Migration", (migrations.Migration,), {"operations": list(operations)})
    return cls("0002_change", "app")


@pytest.mark.integration
class TestViolations:
    def test_flags_a_not_null_column_with_only_a_python_default(self) -> None:
        field = models.BooleanField(default=False)

        found = violations(
            [_migration(migrations.AddField("thing", "flag", field))], _state_with(flag=field)
        )

        assert found == [
            HOW_TO_FIX.format(app="app", migration="0002_change", model="thing", field="flag")
        ]
        assert "db_default=" in found[0]
        assert "apps/workspaces/models.py" in found[0]

    def test_accepts_db_default(self) -> None:
        field = models.BooleanField(default=False, db_default=False)

        assert (
            violations(
                [_migration(migrations.AddField("thing", "flag", field))], _state_with(flag=field)
            )
            == []
        )

    def test_accepts_a_later_migration_that_sets_db_default(self) -> None:
        added = models.BooleanField(default=False)
        final = models.BooleanField(default=False, db_default=False)

        assert (
            violations(
                [_migration(migrations.AddField("thing", "flag", added))], _state_with(flag=final)
            )
            == []
        )

    def test_accepts_a_nullable_column(self) -> None:
        field = models.IntegerField(null=True)

        assert (
            violations([_migration(migrations.AddField("thing", "n", field))], _state_with(n=field))
            == []
        )

    def test_accepts_a_primary_key(self) -> None:
        state = ProjectState()
        migrations.CreateModel(
            "Thing", [("code", models.CharField(max_length=5, primary_key=True))]
        ).state_forwards("app", state)
        field = models.CharField(max_length=5, primary_key=True)

        assert violations([_migration(migrations.AddField("thing", "code", field))], state) == []

    def test_accepts_a_field_of_a_table_created_in_the_same_migration(self) -> None:
        field = models.BooleanField(default=False)
        migration = _migration(
            migrations.CreateModel("Thing", [("id", models.AutoField(primary_key=True))]),
            migrations.AddField("thing", "flag", field),
        )

        assert violations([migration], _state_with(flag=field)) == []

    def test_ignores_a_field_removed_later(self) -> None:
        field = models.BooleanField(default=False)

        assert (
            violations([_migration(migrations.AddField("thing", "flag", field))], _state_with())
            == []
        )
