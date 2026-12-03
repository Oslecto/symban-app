import pytest
from django.conf import settings
from django.core.checks import INFO
from django.test import override_settings

from apps.tasks.checks import attachments_storage


@pytest.mark.integration
class TestAttachmentsStorageCheck:
    def test_silent_with_a_storage(self) -> None:
        assert attachments_storage(None) == []

    def test_says_attachments_are_off_without_one_without_failing_a_deploy_check(self) -> None:
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without):
            [message] = attachments_storage(None)

        # INFO, below the WARNING that `check --deploy --fail-level WARNING` fails on.
        assert (message.id, message.level) == ("tasks.I001", INFO)
        assert "ATTACHMENTS_S3_BUCKET" in (message.hint or "")
