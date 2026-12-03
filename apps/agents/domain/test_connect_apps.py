import pytest

from apps.agents.domain.connect_apps import CONNECT_APPS


@pytest.mark.unit
class TestConnectApps:
    def test_lists_the_apps_of_the_design_in_order(self) -> None:
        # K121 Design, part 2/2: Claude, ChatGPT and Grok, then any other app.
        assert [app.key for app in CONNECT_APPS] == ["claude", "chatgpt", "grok", "other"]

    def test_grok_is_one_app_used_on_grok_com_or_in_grok_bot(self) -> None:
        # Decision 2: one "Grok" choice and a "Where do you use Grok?" pick,
        # not two Grok rows on the first step.
        places = {
            app.key: [(place.key, place.label, place.name) for place in app.places]
            for app in CONNECT_APPS
        }

        assert places.get("grok") == [
            ("grok-com", "grok.com", "Grok"),
            ("grok-bot", "Grok Bot", "Grok Bot"),
        ]

    def test_keys_are_unique_because_they_name_html_ids(self) -> None:
        keys = [app.key for app in CONNECT_APPS] + [
            place.key for app in CONNECT_APPS for place in app.places
        ]

        assert len(keys) == len(set(keys))

    def test_every_place_has_numbered_steps(self) -> None:
        # The steps are Markdown rendered as an ordered list (the `markdown`
        # filter): each one starts "1. ".
        places = [place for app in CONNECT_APPS for place in app.places]

        assert len(places) == 5
        assert all(place.steps.startswith("1. ") for place in places)
