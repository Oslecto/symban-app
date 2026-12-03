import pytest
from django.utils.timezone import now

from apps.analytics._amplitude_helpers import FakeAmplitude
from apps.analytics.domain.events import ONBOARDING_STEP_VIEWED
from apps.analytics.domain.onboarding_steps import OnboardingStepView
from apps.analytics.models import OutboxEvent
from apps.analytics.usecases import record_onboarding_step, send_event

VIEW = OnboardingStepView(step="connect", source="banner", app="claude")


@pytest.mark.integration
@pytest.mark.django_db
class TestRecordOnboardingStep:
    def test_records_the_step_under_the_person_and_the_workspace(self, amplitude_on: str) -> None:
        before = int(now().timestamp() * 1000)

        record_onboarding_step.execute(user_id=7, workspace_id=3, view=VIEW)

        [row] = OutboxEvent.objects.all()
        payload = dict(row.payload)
        sent_at = payload.pop("time")
        assert payload == {
            "event_type": ONBOARDING_STEP_VIEWED,
            "user_id": "7",
            "insert_id": str(row.insert_id),
            "groups": {"workspace": "3"},
            "event_properties": {
                "step": "connect",
                "source": "banner",
                "app": "claude",
                "workspace_id": 3,
            },
        }
        assert before - 1 <= sent_at <= int(now().timestamp() * 1000)

    def test_without_the_api_key_records_nothing(self) -> None:
        record_onboarding_step.execute(user_id=7, workspace_id=3, view=VIEW)

        assert OutboxEvent.objects.count() == 0

    def test_each_opening_is_an_event(self, amplitude_on: str) -> None:
        record_onboarding_step.execute(user_id=7, workspace_id=3, view=VIEW)
        record_onboarding_step.execute(user_id=7, workspace_id=3, view=VIEW)

        assert OutboxEvent.objects.count() == 2

    def test_replay_of_the_send_job_reaches_amplitude_once(
        self, fake_amplitude: FakeAmplitude
    ) -> None:
        record_onboarding_step.execute(user_id=7, workspace_id=3, view=VIEW)
        row = OutboxEvent.objects.get()

        send_event.execute(row.pk)
        send_event.execute(row.pk)

        [event] = fake_amplitude.events
        assert (event["event_type"], event["user_id"]) == (ONBOARDING_STEP_VIEWED, "7")
