import pytest
from django.template import Context, Template
from django.test import override_settings

pytestmark = pytest.mark.unit


def render(template: str, **context: object) -> str:
    return Template("{% load site_urls %}" + template).render(Context(context))


def test_board_url_is_the_canonical_board_path() -> None:
    assert render("{% board_url 1 name %}", name="Symban") == "/b/1-symban/"


def test_card_url_is_the_canonical_card_path() -> None:
    html = render("{% card_url 1 board 1328 'K345' title %}", board="Symban", title="URL amigável")

    assert html == "/b/1-symban/t/1328-k345-url-amigavel/"


def test_card_url_as_a_variable_feeds_absolute_url() -> None:
    template = "{% card_url 1 'Symban' 7 'K2' 'Fix' as path %}{% absolute_url path %}"

    with override_settings(PUBLIC_BASE_URL="https://symban.app"):
        assert render(template) == "https://symban.app/b/1-symban/t/7-k2-fix/"
