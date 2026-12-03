"""K208: signup_completed goes to the outbox in the caller's transaction:
it commits with the account, or rolls back with it."""

import pytest
from django.db import transaction
from pytest_django import DjangoAssertNumQueries

from apps.analytics._outbox_helpers import recorded
from apps.analytics.domain.events import SIGNUP_COMPLETED
from apps.analytics.domain.signups import SignupCompletion, SignupMethod
from apps.analytics.usecases import record_signup_completed
from apps.workspaces.factories import WorkspaceFactory

DEVICE_ID = "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"


@pytest.fixture
def completion(db: None) -> SignupCompletion:
    return SignupCompletion(
        person_id=5,
        workspace_id=WorkspaceFactory.create(name="Ana's workspace").id,
        method=SignupMethod.PUBLIC,
        workspace_owner=True,
        device_id=DEVICE_ID,
    )


class Refused(Exception):
    pass


@pytest.mark.integration
@pytest.mark.django_db
class TestRecordSignupCompleted:
    def test_records_the_event_with_the_workspaces_name(
        self, completion: SignupCompletion, amplitude_on: str
    ) -> None:
        record_signup_completed.execute(completion)

        [payload] = recorded(SIGNUP_COMPLETED)
        assert {key: payload[key] for key in ("user_id", "device_id", "event_properties")} == {
            "user_id": "5",
            "device_id": DEVICE_ID,
            "event_properties": {
                "signup_method": "public",
                "is_workspace_owner": True,
                "workspace_id": completion.workspace_id,
                "workspace_name": "Ana's workspace",
            },
        }

    def test_rolls_back_with_the_callers_transaction(
        self, completion: SignupCompletion, amplitude_on: str
    ) -> None:
        with pytest.raises(Refused), transaction.atomic():
            record_signup_completed.execute(completion)
            raise Refused()

        assert recorded(SIGNUP_COMPLETED) == []

    def test_records_nothing_and_reads_nothing_with_analytics_off(
        self, completion: SignupCompletion, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        with django_assert_num_queries(0):
            record_signup_completed.execute(completion)

        assert recorded(SIGNUP_COMPLETED) == []
