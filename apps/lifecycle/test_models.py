import pytest

from apps.analytics.domain.signups import SignupMethod
from apps.lifecycle.domain.emails import EmailKind, EmailStatus
from apps.lifecycle.domain.onboarding import OnboardingKind, OnboardingStatus
from apps.lifecycle.models import (
    KINDS,
    ONBOARDING_KINDS,
    ONBOARDING_STATUSES,
    SIGNUP_METHODS,
    STATUSES,
)


@pytest.mark.unit
def test_model_kinds_mirror_the_domain() -> None:
    assert tuple(kind.value for kind in EmailKind) == KINDS


@pytest.mark.unit
def test_model_statuses_mirror_the_domain() -> None:
    assert tuple(status.value for status in EmailStatus) == STATUSES


@pytest.mark.unit
def test_onboarding_kinds_and_statuses_mirror_the_domain() -> None:
    assert tuple(kind.value for kind in OnboardingKind) == ONBOARDING_KINDS
    assert tuple(status.value for status in OnboardingStatus) == ONBOARDING_STATUSES


@pytest.mark.unit
def test_onboarding_methods_mirror_the_signup_methods() -> None:
    assert tuple(method.value for method in SignupMethod) == SIGNUP_METHODS
