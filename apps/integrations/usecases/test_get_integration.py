import pytest

from apps.boards.factories import BoardFactory
from apps.integrations.domain.exceptions import IntegrationNotFound
from apps.integrations.factories import IntegrationFactory
from apps.integrations.usecases import get_integration


@pytest.mark.integration
@pytest.mark.django_db
class TestGetIntegration:
    def test_returns_the_workspaces_integration(self) -> None:
        integration = IntegrationFactory.create(name="Sentry")

        found = get_integration.execute(integration.board.workspace_id, integration.pk)

        assert (found.pk, found.name, found.column.name) == (integration.pk, "Sentry", "To do")

    def test_one_of_another_workspace_is_not_found(self) -> None:
        integration = IntegrationFactory.create()

        with pytest.raises(IntegrationNotFound):
            get_integration.execute(BoardFactory.create().workspace_id, integration.pk)
