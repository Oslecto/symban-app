from datetime import UTC, datetime

import pytest

from apps.analytics.domain.events import SIGNUP_COMPLETED, AnalyticsEvent
from apps.analytics.domain.signups import (
    SignupCompletion,
    SignupMethod,
    sendable_device_id,
    signup_completed_event,
)

AT = datetime(2026, 11, 19, 22, tzinfo=UTC)
DEVICE_ID = "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"


@pytest.mark.unit
class TestSignupCompletedEvent:
    def test_a_public_sign_up_that_made_a_workspace_counts_under_the_person(self) -> None:
        completion = SignupCompletion(
            person_id=5,
            workspace_id=9,
            method=SignupMethod.PUBLIC,
            workspace_owner=True,
            device_id=DEVICE_ID,
        )

        assert signup_completed_event(completion, "Ana's workspace", AT) == AnalyticsEvent(
            SIGNUP_COMPLETED,
            time=AT,
            user_id=5,
            device_id=DEVICE_ID,
            workspace_id=9,
            properties={
                "signup_method": "public",
                "is_workspace_owner": True,
                "workspace_name": "Ana's workspace",
            },
        )

    def test_an_invited_person_without_a_device_sends_none(self) -> None:
        completion = SignupCompletion(
            person_id=6, workspace_id=3, method=SignupMethod.INVITE, workspace_owner=False
        )

        assert signup_completed_event(completion, "Acme", AT) == AnalyticsEvent(
            SIGNUP_COMPLETED,
            time=AT,
            user_id=6,
            workspace_id=3,
            properties={
                "signup_method": "invite",
                "is_workspace_owner": False,
                "workspace_name": "Acme",
            },
        )


@pytest.mark.unit
class TestSendableDeviceId:
    def test_our_cookie_is_sent(self) -> None:
        assert sendable_device_id(DEVICE_ID, gpc="", dnt="0") == DEVICE_ID

    @pytest.mark.parametrize(
        "cookie",
        [
            f"urn:uuid:{DEVICE_ID}",
            f"{{{DEVICE_ID}}}",
            DEVICE_ID.upper(),
            DEVICE_ID.replace("-", ""),
        ],
        ids=["urn", "braces", "upper case", "no dashes"],
    )
    def test_another_spelling_of_our_uuid_is_sent_in_the_canonical_form(self, cookie: str) -> None:
        assert sendable_device_id(cookie, gpc="", dnt="") == DEVICE_ID

    @pytest.mark.parametrize(
        ("cookie", "gpc", "dnt"),
        [
            (None, "", ""),
            ("", "", ""),
            ("not-a-uuid", "", ""),
            (DEVICE_ID, "1", ""),
            (DEVICE_ID, "", " 1 "),
        ],
        ids=["no cookie", "empty", "not ours", "global privacy control", "do not track"],
    )
    def test_nothing_without_our_cookie_or_after_an_opt_out(
        self, cookie: str | None, gpc: str, dnt: str
    ) -> None:
        assert sendable_device_id(cookie, gpc=gpc, dnt=dnt) is None
