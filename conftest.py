"""Every pytest run holds its test database's lock (K348, `scripts/db_lock.py`).

At the repo root so pytest loads it for any run (apps, core, config, scripts),
e2e runs included. Only the controller takes the lock: pytest-xdist workers
are part of its run, and they would wait for it forever.
"""

from typing import IO

import pytest
from django.conf import settings

from scripts import db_lock

_held: list[IO[str]] = []


def pytest_configure(config: pytest.Config) -> None:
    if hasattr(config, "workerinput"):
        return
    capture = config.pluginmanager.getplugin("capturemanager")

    def announce(message: str) -> None:
        # The global capture is already on: shown only with it off.
        with capture.global_and_fixture_disabled():
            print(message, flush=True)

    _held.append(db_lock.acquire(settings.DATABASES["default"]["NAME"], announce))


def pytest_unconfigure(config: pytest.Config) -> None:
    while _held:
        db_lock.release(_held.pop())
