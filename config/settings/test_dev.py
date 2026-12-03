import importlib
import sys
from collections.abc import Iterator

import environ
import pytest

from config.settings import base


@pytest.fixture
def reload_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Leave base and dev as the rest of the suite expects them."""
    yield
    monkeypatch.undo()
    importlib.reload(base)
    sys.modules.pop("config.settings.dev", None)
    importlib.import_module("config.settings.dev")


@pytest.mark.unit
@pytest.mark.usefixtures("reload_settings")
def test_dev_never_sends_analytics_even_with_a_key_in_the_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # K206: the tests run on the dev settings; a key in a developer's .env
    # must not mix their events with production's.
    monkeypatch.setenv("AMPLITUDE_API_KEY", "amp-in-a-dev-env")
    monkeypatch.setattr(environ.Env, "read_env", lambda *args, **kwargs: None)
    importlib.reload(base)
    sys.modules.pop("config.settings.dev", None)

    dev = importlib.import_module("config.settings.dev")

    assert base.AMPLITUDE_API_KEY == "amp-in-a-dev-env"
    assert dev.AMPLITUDE_API_KEY == ""


@pytest.mark.unit
def test_dev_turns_the_admin_on() -> None:
    dev = importlib.import_module("config.settings.dev")

    assert dev.DJANGO_ADMIN_ENABLED is True
