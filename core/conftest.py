"""The browser (e2e) setup of apps/conftest.py, for the e2e tests of core's
pages (the public home, K278.3). A conftest only reaches the tests under its
own folder, so core takes the same fixtures and hook instead of copying
them: one place decides the live server, the viewports and the waits."""

from apps.conftest import (
    browser_context_args,
    page,
    pytest_generate_tests,
    pytest_runtest_protocol,
)

__all__ = ["browser_context_args", "page", "pytest_generate_tests", "pytest_runtest_protocol"]
