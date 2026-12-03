"""Send one test event to Amplitude and say whether the key and the region
answer (K206.2). Never prints the key."""

from django.core.management.base import BaseCommand, CommandError

from apps.analytics.domain.events import CHECK_EVENT
from apps.analytics.domain.exceptions import AnalyticsOff, AnalyticsRejected, AnalyticsUnavailable
from apps.analytics.usecases import check_amplitude

# Amplitude answers 401 for a wrong key, and for a right key sent to the US
# endpoint when the project lives in the EU region.
UNAUTHORIZED = 401


class Command(BaseCommand):
    help = "Send a test event to Amplitude to check AMPLITUDE_API_KEY and the region."

    def handle(self, *args: object, **options: object) -> None:
        try:
            check_amplitude.execute()
        except AnalyticsOff:
            raise CommandError(
                "Analytics is off: AMPLITUDE_API_KEY is not set. Nothing was sent."
            ) from None
        except AnalyticsUnavailable as exc:
            if exc.status == UNAUTHORIZED:
                raise CommandError(
                    "Amplitude refused the key (HTTP 401). Check AMPLITUDE_API_KEY; if the "
                    "project is in the EU region, amplitude_gateway.API_URL must be "
                    "https://api.eu.amplitude.com/2/httpapi."
                ) from None
            raise CommandError(str(exc)) from None
        except AnalyticsRejected as exc:
            raise CommandError(str(exc)) from None
        device = check_amplitude.DEVICE_ID
        self.stdout.write(f"Amplitude took the test event {CHECK_EVENT} (device_id {device}).")
        self.stdout.write(f"Look for it in Amplitude: User Lookup, device {device}.")
