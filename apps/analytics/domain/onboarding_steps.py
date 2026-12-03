"""A step of the onboarding assistant a person opened (K320,
`onboarding_step_viewed`): which step, which AI app and whether the setup
banner sent them. Pure: no Django.

Only our own words leave: the step, the app's key from our list and the
source. No email, no name, no card text (EVENTS in events.py allows these
three properties and nothing else).
"""

import re
from dataclasses import dataclass

from apps.analytics.domain.exceptions import InvalidAnalyticsEvent

# The assistant's pages (K189): pick the app, connect it, send the sentence
# and watch the list, make a board without AI, and the end of the AI path.
STEPS = frozenset({"app", "connect", "talk", "board_manual", "ready"})
# The banner on the board (K320) links back into the assistant with
# `from=banner`; every other way in is the assistant itself.
BANNER = "banner"
WIZARD = "wizard"
SOURCES = frozenset({BANNER, WIZARD})
# An app's key in apps/agents/domain/connect_apps.py: lower case, short.
APP_KEY = re.compile(r"[a-z0-9_-]{1,32}")


@dataclass(frozen=True)
class OnboardingStepView:
    step: str
    source: str
    app: str | None = None

    def __post_init__(self) -> None:
        if self.step not in STEPS:
            raise InvalidAnalyticsEvent(f"Onboarding step {self.step!r} does not exist.")
        if self.source not in SOURCES:
            raise InvalidAnalyticsEvent(f"Onboarding source {self.source!r} does not exist.")
        if self.app is not None and not APP_KEY.fullmatch(self.app):
            raise InvalidAnalyticsEvent("An onboarding step's app must be an app's key.")


def onboarding_step_properties(view: OnboardingStepView) -> dict[str, str]:
    properties = {"step": view.step, "source": view.source}
    if view.app is not None:
        properties["app"] = view.app
    return properties


def source_from(value: str) -> str:
    """The `from` of the assistant's URL as a source: only the banner's own
    value counts as the banner."""
    return BANNER if value == BANNER else WIZARD
