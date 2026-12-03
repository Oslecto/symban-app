from typing import Any

import pytest
from django.core.checks import INFO
from django.core.checks.registry import registry

from core.checks import error_reporting_enabled


@pytest.mark.integration
class TestErrorReportingEnabledCheck:
    def test_silent_with_a_dsn(self, settings: Any) -> None:
        settings.SENTRY_DSN = "https://public@sentry.invalid/1"

        assert error_reporting_enabled(None) == []

    def test_says_error_reporting_is_off_without_failing_a_deploy_check(
        self, settings: Any
    ) -> None:
        settings.SENTRY_DSN = ""

        [message] = error_reporting_enabled(None)

        # INFO, below the WARNING that `check --deploy --fail-level WARNING` fails on.
        assert (message.id, message.level) == ("observability.I001", INFO)
        assert message.msg == "Error reporting is off: SENTRY_DSN is not set."
        assert message.hint == "Set SENTRY_DSN on the web and the worker service."

    def test_runs_only_on_deploy_checks(self) -> None:
        assert error_reporting_enabled in registry.get_checks(include_deployment_checks=True)
        assert error_reporting_enabled not in registry.get_checks()
