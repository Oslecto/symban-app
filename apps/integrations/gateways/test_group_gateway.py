import pytest

from apps.integrations.factories import IntegrationFactory
from apps.integrations.gateways import group_gateway
from apps.integrations.models import IntegrationGroup
from apps.tasks.factories import TaskFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestGroups:
    def test_a_group_with_no_task_yet_is_none(self) -> None:
        assert group_gateway.find_task(IntegrationFactory.create().pk, "db-1") is None

    def test_points_a_group_at_a_task_and_finds_it(self) -> None:
        integration = IntegrationFactory.create()
        task = TaskFactory.create(column=integration.column)

        group_gateway.point_group(integration.pk, "db-1", task.pk)

        assert group_gateway.find_task(integration.pk, "db-1") == task
        assert group_gateway.find_task(IntegrationFactory.create().pk, "db-1") is None

    def test_repointing_a_group_keeps_one_row(self) -> None:
        integration = IntegrationFactory.create()
        first = TaskFactory.create(column=integration.column)
        second = TaskFactory.create(column=integration.column)
        group_gateway.point_group(integration.pk, "db-1", first.pk)

        group_gateway.point_group(integration.pk, "db-1", second.pk)

        assert list(IntegrationGroup.objects.values_list("key", "task_id")) == [("db-1", second.pk)]

    def test_a_deleted_task_takes_its_group_away(self) -> None:
        integration = IntegrationFactory.create()
        task = TaskFactory.create(column=integration.column)
        group_gateway.point_group(integration.pk, "db-1", task.pk)

        task.delete()

        assert group_gateway.find_task(integration.pk, "db-1") is None
