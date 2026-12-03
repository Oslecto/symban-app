import pytest
from django.test import override_settings
from django.utils import timezone

from apps.integrations.domain.exceptions import IntegrationNotFound
from apps.integrations.domain.form_sending import BlockedReason
from apps.integrations.factories import FormIntegrationFactory, IntegrationFactory
from apps.integrations.gateways import ratelimit_gateway
from apps.integrations.usecases import count_blocked_sendings
from apps.workspaces.factories import WorkspaceFactory

REDIS_DOWN = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    "ratelimit": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": "redis://127.0.0.1:1",
        "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1},
    },
}


@pytest.mark.integration
@pytest.mark.django_db
class TestCountBlockedSendings:
    def test_a_forms_sendings_turned_away_in_the_last_day(self) -> None:
        integration = FormIntegrationFactory.create()
        now = timezone.now()
        ratelimit_gateway.count_blocked(integration.public_id, BlockedReason.SPAM_CHECK, now)
        ratelimit_gateway.count_blocked(integration.public_id, BlockedReason.SPAM_CHECK, now)
        ratelimit_gateway.count_blocked(integration.public_id, BlockedReason.TOO_MANY, now)

        blocked = count_blocked_sendings.execute(integration.board.workspace_id, integration.pk)

        assert blocked == {BlockedReason.SPAM_CHECK: 2, BlockedReason.TOO_MANY: 1}

    def test_a_webhook_integration_has_none_to_count(self) -> None:
        integration = IntegrationFactory.create()

        assert (
            count_blocked_sendings.execute(integration.board.workspace_id, integration.pk) is None
        )

    @override_settings(CACHES=REDIS_DOWN)
    def test_unknown_while_redis_is_down(self) -> None:
        integration = FormIntegrationFactory.create()

        assert (
            count_blocked_sendings.execute(integration.board.workspace_id, integration.pk) is None
        )

    def test_another_workspaces_integration_is_not_found(self) -> None:
        integration = FormIntegrationFactory.create()

        with pytest.raises(IntegrationNotFound):
            count_blocked_sendings.execute(WorkspaceFactory.create().pk, integration.pk)
