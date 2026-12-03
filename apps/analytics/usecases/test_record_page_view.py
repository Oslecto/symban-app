import pytest
from django.utils.timezone import now

from apps.analytics._amplitude_helpers import FakeAmplitude
from apps.analytics.domain.events import LANDING_VIEWED
from apps.analytics.domain.page_views import PageVisit, device_id_from
from apps.analytics.models import OutboxEvent
from apps.analytics.usecases import record_page_view, send_event

BROWSER = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
DEVICE_ID = "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"
VISIT = PageVisit(
    path="/",
    signed_in=False,
    user_agent=BROWSER,
    referer="https://news.ycombinator.com/item?id=1",
    query={"utm_source": "hn", "utm_campaign": "launch", "ref": "x"},
)


@pytest.mark.integration
@pytest.mark.django_db
class TestRecordPageView:
    def test_records_landing_viewed_for_the_device(self, amplitude_on: str) -> None:
        before = int(now().timestamp() * 1000)

        device_id = record_page_view.execute(VISIT, DEVICE_ID)

        assert device_id == DEVICE_ID
        [row] = OutboxEvent.objects.all()
        payload = dict(row.payload)
        sent_at = payload.pop("time")
        assert payload == {
            "event_type": LANDING_VIEWED,
            "device_id": DEVICE_ID,
            "insert_id": str(row.insert_id),
            "event_properties": {
                "path": "/",
                "referrer": "news.ycombinator.com",
                "utm_source": "hn",
                "utm_campaign": "launch",
            },
        }
        assert before - 1 <= sent_at <= int(now().timestamp() * 1000)

    @pytest.mark.parametrize("cookie", [None, "", "not-a-uuid"])
    def test_a_missing_or_foreign_cookie_gets_a_new_device_id(
        self, amplitude_on: str, cookie: str | None
    ) -> None:
        device_id = record_page_view.execute(VISIT, cookie)

        assert device_id is not None and device_id_from(device_id) == device_id != cookie
        assert OutboxEvent.objects.get().payload["device_id"] == device_id

    @pytest.mark.parametrize(
        "visit",
        [
            PageVisit(path="/", signed_in=True, user_agent=BROWSER),
            PageVisit(path="/", signed_in=False, user_agent=BROWSER, gpc="1"),
            PageVisit(path="/", signed_in=False, user_agent="Googlebot/2.1"),
        ],
        ids=["signed-in", "gpc", "bot"],
    )
    def test_an_untracked_visit_records_nothing_and_keeps_no_device(
        self, amplitude_on: str, visit: PageVisit
    ) -> None:
        assert record_page_view.execute(visit, DEVICE_ID) is None
        assert OutboxEvent.objects.count() == 0

    def test_without_the_api_key_records_nothing_and_keeps_no_device(self) -> None:
        assert record_page_view.execute(VISIT, None) is None
        assert OutboxEvent.objects.count() == 0

    def test_each_load_is_an_event(self, amplitude_on: str) -> None:
        record_page_view.execute(VISIT, DEVICE_ID)
        record_page_view.execute(VISIT, DEVICE_ID)

        assert OutboxEvent.objects.count() == 2

    def test_replay_of_the_send_job_reaches_amplitude_once(
        self, fake_amplitude: FakeAmplitude
    ) -> None:
        record_page_view.execute(VISIT, DEVICE_ID)
        row = OutboxEvent.objects.get()

        send_event.execute(row.pk)
        send_event.execute(row.pk)

        [event] = fake_amplitude.events
        assert (event["event_type"], event["device_id"]) == (LANDING_VIEWED, DEVICE_ID)
