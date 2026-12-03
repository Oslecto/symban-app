import pytest

from apps.analytics.domain.exceptions import InvalidAnalyticsEvent
from apps.analytics.domain.onboarding_steps import (
    OnboardingStepView,
    onboarding_step_properties,
    source_from,
)


@pytest.mark.unit
class TestOnboardingStepView:
    @pytest.mark.parametrize("step", ["app", "connect", "talk", "board_manual", "ready"])
    def test_takes_each_step_of_the_assistant(self, step: str) -> None:
        assert OnboardingStepView(step=step, source="wizard").step == step

    def test_refuses_a_step_the_assistant_does_not_have(self) -> None:
        with pytest.raises(InvalidAnalyticsEvent, match="'welcome'"):
            OnboardingStepView(step="welcome", source="wizard")

    def test_refuses_a_source_other_than_banner_or_wizard(self) -> None:
        with pytest.raises(InvalidAnalyticsEvent, match="'email'"):
            OnboardingStepView(step="app", source="email")

    @pytest.mark.parametrize("app", ["", "Claude", "a" * 33, "claude app", "x@y.z"])
    def test_refuses_an_app_that_is_not_a_short_key(self, app: str) -> None:
        # The app is a key from our own list (claude, chatgpt...): anything
        # else could carry text a person typed.
        with pytest.raises(InvalidAnalyticsEvent, match="app"):
            OnboardingStepView(step="connect", source="wizard", app=app)


@pytest.mark.unit
class TestOnboardingStepProperties:
    def test_names_the_step_the_source_and_the_app(self) -> None:
        view = OnboardingStepView(step="connect", source="banner", app="claude")

        assert onboarding_step_properties(view) == {
            "step": "connect",
            "source": "banner",
            "app": "claude",
        }

    def test_leaves_the_app_out_when_there_is_none(self) -> None:
        view = OnboardingStepView(step="board_manual", source="wizard")

        assert onboarding_step_properties(view) == {"step": "board_manual", "source": "wizard"}


@pytest.mark.unit
class TestSourceFrom:
    def test_the_banner_link_counts_as_the_banner(self) -> None:
        assert source_from("banner") == "banner"

    @pytest.mark.parametrize("value", ["", "wizard", "Banner", "email"])
    def test_anything_else_is_the_assistant_itself(self, value: str) -> None:
        assert source_from(value) == "wizard"
