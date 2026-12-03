"""K345: a dispatch names its board's and its task's page, absolute, so an
agent can paste a link with context into a card or a chat."""

from typing import Any

import pytest

from apps.dispatches._dispatch_helpers import agent_with_webhook
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.models import WebhookDelivery
from apps.dispatches.usecases import dispatch_to_agent
from apps.tasks.factories import TaskFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestPayloadUrls:
    def test_a_task_dispatch_carries_the_board_and_card_urls(
        self,
        settings: Any,  # pytest-django exports no type for it
    ) -> None:
        settings.PUBLIC_BASE_URL = "https://symban.app"
        task = TaskFactory.create(title="Ação rápida", column__board__name="Sales Pipeline")
        agent = agent_with_webhook(task)

        dispatch_id = dispatch_to_agent.execute(agent.id, DispatchEvent.TASK_ASSIGNED, task.id)

        payload = WebhookDelivery.objects.get(dispatch_id=dispatch_id).payload
        board = f"https://symban.app/b/{task.board_id}-sales-pipeline/"
        assert payload["board"]["url"] == board
        assert payload["task"]["url"] == f"{board}t/{task.id}-{task.key.lower()}-acao-rapida/"
