from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Any

import pytest

from apps.analytics.domain.milestones import MilestoneKind
from apps.analytics.domain.signups import SignupCompletion, SignupMethod
from apps.analytics.gateways import milestone_gateway
from apps.lifecycle._onboarding_helpers import onboarding_events, onboarding_on
from apps.lifecycle.usecases import record_signup_event
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory

AT = datetime(2026, 11, 22, 15, 4, 5, tzinfo=UTC)

Capture = Callable[..., AbstractContextManager[list[Callable[[], None]]]]


def _own_workspace() -> SignupCompletion:
    """Someone who signed up with a workspace of their own."""
    membership = MembershipFactory.create(role=Role.OWNER)
    return SignupCompletion(
        person_id=membership.user_id,
        workspace_id=membership.workspace_id,
        method=SignupMethod.PUBLIC,
        workspace_owner=True,
    )


def _invited_by(owner_id: int) -> SignupCompletion:
    """Someone who joined, as a member, a workspace `owner_id` owns."""
    workspace = WorkspaceFactory.create()
    MembershipFactory.create(workspace=workspace, user_id=owner_id, role=Role.OWNER)
    member = MembershipFactory.create(workspace=workspace, role=Role.MEMBER)
    return SignupCompletion(
        person_id=member.user_id,
        workspace_id=workspace.pk,
        method=SignupMethod.INVITE,
        workspace_owner=False,
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestRecordSignupEvent:
    def test_an_external_sign_up_is_one_event_queued_on_commit(
        self, settings: Any, django_capture_on_commit_callbacks: Capture
    ) -> None:
        onboarding_on(settings)
        completion = _own_workspace()

        with django_capture_on_commit_callbacks() as jobs:
            recorded = record_signup_event.execute(completion, AT)

        assert recorded is True
        assert onboarding_events() == [
            ("signup", completion.person_id, completion.workspace_id, "public", AT, "pending")
        ]
        assert len(jobs) == 1

    def test_idempotent_record_onboarding_event(
        self, settings: Any, django_capture_on_commit_callbacks: Capture
    ) -> None:
        onboarding_on(settings)
        completion = _own_workspace()

        with django_capture_on_commit_callbacks() as jobs:
            first = record_signup_event.execute(completion, AT)
            second = record_signup_event.execute(completion, AT)

        assert (first, second, len(onboarding_events()), len(jobs)) == (True, False, 1, 1)

    def test_an_invited_sign_up_says_so(self, settings: Any) -> None:
        onboarding_on(settings)
        completion = _invited_by(UserFactory.create().pk)

        record_signup_event.execute(completion, AT)

        [(_, _, _, method, _, _)] = onboarding_events()
        assert method == "invite"

    def test_an_internal_person_sends_nothing(self, settings: Any) -> None:
        completion = _own_workspace()
        onboarding_on(settings, internal=(completion.person_id,))

        assert record_signup_event.execute(completion, AT) is False
        assert onboarding_events() == []

    def test_joining_an_internal_owners_workspace_sends_nothing(self, settings: Any) -> None:
        owner = UserFactory.create()
        onboarding_on(settings, internal=(owner.pk,))

        record_signup_event.execute(_invited_by(owner.pk), AT)

        assert onboarding_events() == []

    @pytest.mark.parametrize(
        ("url", "secret"),
        [("", "symh_x"), ("https://symban.app/hooks/ig_x/", ""), ("http://symban.app/", "s")],
    )
    def test_without_a_url_and_secret_nothing_is_recorded(
        self, settings: Any, url: str, secret: str
    ) -> None:
        settings.ONBOARDING_EVENTS_URL = url
        settings.ONBOARDING_EVENTS_SECRET = secret

        assert record_signup_event.execute(_own_workspace(), AT) is False
        assert onboarding_events() == []


@pytest.mark.integration
@pytest.mark.django_db
class TestLateJoiner:
    """Someone who joins a workspace that already reached its milestones:
    their sign-up announces those milestones too, right after it."""

    def test_gets_the_milestones_the_workspace_already_reached(
        self, settings: Any, django_capture_on_commit_callbacks: Capture
    ) -> None:
        onboarding_on(settings)
        completion = _invited_by(UserFactory.create().pk)
        milestone_gateway.claim(MilestoneKind.WORKSPACE_FIRST_AGENT, completion.workspace_id)
        milestone_gateway.claim(MilestoneKind.WORKSPACE_FIRST_AGENT_WRITE, completion.workspace_id)

        with django_capture_on_commit_callbacks() as jobs:
            record_signup_event.execute(completion, AT)

        person, workspace = completion.person_id, completion.workspace_id
        assert onboarding_events() == [
            ("signup", person, workspace, "invite", AT, "pending"),
            ("agent_connected", person, workspace, "invite", AT, "pending"),
            ("first_card", person, workspace, "invite", AT, "pending"),
        ]
        assert len(jobs) == 3

    def test_gets_only_the_milestones_reached(self, settings: Any) -> None:
        onboarding_on(settings)
        completion = _invited_by(UserFactory.create().pk)
        milestone_gateway.claim(MilestoneKind.WORKSPACE_FIRST_AGENT, completion.workspace_id)

        record_signup_event.execute(completion, AT)

        assert [kind for kind, *_ in onboarding_events()] == ["signup", "agent_connected"]

    def test_a_workspace_without_milestones_announces_the_sign_up_only(self, settings: Any) -> None:
        onboarding_on(settings)

        record_signup_event.execute(_own_workspace(), AT)

        assert [kind for kind, *_ in onboarding_events()] == ["signup"]

    def test_idempotent_late_joiner_sign_up(
        self, settings: Any, django_capture_on_commit_callbacks: Capture
    ) -> None:
        onboarding_on(settings)
        completion = _invited_by(UserFactory.create().pk)
        milestone_gateway.claim(MilestoneKind.WORKSPACE_FIRST_AGENT, completion.workspace_id)

        with django_capture_on_commit_callbacks() as jobs:
            record_signup_event.execute(completion, AT)
            record_signup_event.execute(completion, AT)

        assert (len(onboarding_events()), len(jobs)) == (2, 2)

    def test_an_internal_sign_up_announces_no_milestone(self, settings: Any) -> None:
        owner = UserFactory.create()
        onboarding_on(settings, internal=(owner.pk,))
        completion = _invited_by(owner.pk)
        milestone_gateway.claim(MilestoneKind.WORKSPACE_FIRST_AGENT, completion.workspace_id)

        record_signup_event.execute(completion, AT)

        assert onboarding_events() == []
