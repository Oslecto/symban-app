"""K141.1: adding the role makes every existing member an owner, and the
migration rolls back. K141.2: the second deploy makes a membership
inserted without a role a member, and keeps every role already stored."""

from collections.abc import Iterator
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.workspaces.models import Membership

BEFORE = [("workspaces", "0001_initial")]
AFTER = [("workspaces", "0002_membership_role")]
MEMBER_DEFAULT = [("workspaces", "0003_membership_role_defaults_to_member")]


def _migrate(targets: list[tuple[str, str]]) -> Any:
    """Migrate to `targets` and return the historical apps of that state.
    Any: Django's StateApps is untyped in the stubs."""
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


@pytest.fixture(autouse=True)
def _back_to_latest_schema() -> Iterator[None]:
    # These tests leave the shared test DB at an older migration; later tests
    # expect the current schema.
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _old_membership(apps: Any, username: str) -> Any:
    user = apps.get_model("auth", "User").objects.create(username=username)
    workspace = apps.get_model("workspaces", "Workspace").objects.create(name=f"{username}'s")
    return apps.get_model("workspaces", "Membership").objects.create(user=user, workspace=workspace)


def _role(membership_id: int) -> str:
    """The stored role, reading that column only: the current model has
    columns these older schemas lack (K219.3, image_id)."""
    return Membership.objects.values_list("role", flat=True).get(pk=membership_id)


@pytest.mark.integration
# transaction=True: migrations run real DDL, which cannot happen inside the
# per-test transaction the default django_db marker wraps around each test.
@pytest.mark.django_db(transaction=True)
def test_existing_members_become_owners() -> None:
    apps = _migrate(BEFORE)
    ana, bruno = _old_membership(apps, "ana"), _old_membership(apps, "bruno")

    _migrate(AFTER)

    rows = Membership.objects.order_by("pk").values_list("pk", "role", "revision")
    assert list(rows) == [(ana.pk, "owner", 0), (bruno.pk, "owner", 0)]


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_an_insert_from_the_previous_release_gets_an_owner() -> None:
    # Code deployed before the column names no role (a personal workspace
    # made during the deploy): its only member must be able to manage it.
    _migrate(AFTER)
    old_apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps

    membership = _old_membership(old_apps, "carla")

    assert _role(membership.pk) == "owner"


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_rolls_back_keeping_the_memberships() -> None:
    _migrate(AFTER)
    apps = MigrationExecutor(connection).loader.project_state(AFTER).apps
    kept = _old_membership(apps, "davi")

    apps = _migrate(BEFORE)

    old = apps.get_model("workspaces", "Membership").objects.get()
    assert (old.pk, old.user.username) == (kept.pk, "davi")
    assert not hasattr(old, "role")


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_after_the_second_deploy_an_insert_without_a_role_gets_a_member() -> None:
    # An insert that names no role (none in this release; a bug, or code
    # written against the K140 schema) must not make an owner.
    _migrate(MEMBER_DEFAULT)
    old_apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps

    membership = _old_membership(old_apps, "edu")

    assert _role(membership.pk) == "member"


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_the_second_deploy_keeps_the_stored_roles() -> None:
    apps = _migrate(AFTER)
    owner = _old_membership(apps, "fabi")
    member = _old_membership(apps, "gil")
    apps.get_model("workspaces", "Membership").objects.filter(pk=member.pk).update(role="member")

    _migrate(MEMBER_DEFAULT)

    rows = Membership.objects.order_by("pk").values_list("pk", "role")
    assert list(rows) == [(owner.pk, "owner"), (member.pk, "member")]
