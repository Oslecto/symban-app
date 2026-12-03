from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Any

import pytest

from apps.analytics.domain.signups import SignupCompletion, SignupMethod
from apps.lifecycle._onboarding_helpers import onboarding_events, onboarding_on
from apps.lifecycle.domain.onboarding import OnboardingKind
from apps.lifecycle.usecases import record_milestone_event, record_signup_event
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

SIGNED_UP = datetime(2026, 11, 22, 15, 4, 5, tzinfo=UTC)
AT = datetime(2026, 11, 22, 16, 0, tzinfo=UTC)

Capture = Callable[..., AbstractContextManager[list[Callable[[], None]]]]


class Team:
    """A workspace whose owner signed up for it and a member who joined it
    by invitation, both announced (`signup` rows)."""

    def __init__(self) -> None:
        self.id = WorkspaceFactory.create().pk
        self.owner_id = self._join(Role.OWNER, SignupMethod.PUBLIC)
        self.member_id = self._join(Role.MEMBER, SignupMethod.INVITE)

    def _join(self, role: Role, method: SignupMethod) -> int:
        person_id: int = MembershipFactory.create(workspace_id=self.id, role=role).user_id
        completion = SignupCompletion(
            person_id=person_id,
            workspace_id=self.id,
            method=method,
            workspace_owner=role is Role.OWNER,
        )
        record_signup_event.execute(completion, SIGNED_UP)
        return person_id


def _milestones() -> list[tuple[str, int, int, str, Any, str]]:
    """The rows that are not sign-ups. Any: a datetime."""
    return [row for row in onboarding_events() if row[0] != "signup"]


@pytest.mark.integration
@pytest.mark.django_db
class TestRecordMilestoneEvent:
    def test_one_event_per_person_who_signed_up_in_the_workspace(
        self, settings: Any, django_capture_on_commit_callbacks: Capture
    ) -> None:
        onboarding_on(settings)
        team = Team()

        with django_capture_on_commit_callbacks() as jobs:
            recorded = record_milestone_event.execute(team.id, OnboardingKind.AGENT_CONNECTED, AT)

        assert recorded == 2
        assert _milestones() == [
            ("agent_connected", team.owner_id, team.id, "public", AT, "pending"),
            ("agent_connected", team.member_id, team.id, "invite", AT, "pending"),
        ]
        assert len(jobs) == 2

    def test_idempotent_record_milestone_event(
        self, settings: Any, django_capture_on_commit_callbacks: Capture
    ) -> None:
        onboarding_on(settings)
        team = Team()

        with django_capture_on_commit_callbacks() as jobs:
            first = record_milestone_event.execute(team.id, OnboardingKind.FIRST_CARD, AT)
            second = record_milestone_event.execute(team.id, OnboardingKind.FIRST_CARD, AT)

        assert (first, second, len(_milestones()), len(jobs)) == (2, 0, 2, 2)

    def test_people_without_a_sign_up_event_get_nothing(self, settings: Any) -> None:
        """Members who signed up before the emitter (no backfill), and the
        people of other workspaces."""
        onboarding_on(settings)
        team = Team()
        MembershipFactory.create(workspace_id=team.id, role=Role.MEMBER)
        Team()

        record_milestone_event.execute(team.id, OnboardingKind.AGENT_CONNECTED, AT)

        assert {person for _, person, *_ in _milestones()} == {team.owner_id, team.member_id}

    def test_without_a_url_and_secret_nothing_is_recorded(self, settings: Any) -> None:
        onboarding_on(settings)
        team = Team()
        settings.ONBOARDING_EVENTS_SECRET = ""

        assert record_milestone_event.execute(team.id, OnboardingKind.AGENT_CONNECTED, AT) == 0
        assert _milestones() == []
