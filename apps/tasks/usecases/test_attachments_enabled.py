import pytest
from django.conf import settings
from django.test import override_settings

from apps.tasks.usecases import attachments_enabled


@pytest.mark.integration
class TestAttachmentsEnabled:
    def test_true_with_a_storage(self) -> None:
        assert attachments_enabled.execute() is True

    def test_false_without_one(self) -> None:
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without):
            assert attachments_enabled.execute() is False
