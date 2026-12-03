"""How long an outbox row waits, and lives (K206.2). Pure: no Django."""

from dataclasses import dataclass
from datetime import timedelta

# A row still pending this long after it was written lost its job (the queue
# failed, the job failed with Amplitude down): the sweep queues it again.
# Younger rows may still have their first job waiting in the queue.
RESEND_AFTER = timedelta(minutes=10)
# Past a day the sweep gives up on a pending row; it waits for the purge.
RESEND_WITHIN = timedelta(hours=24)
# Amplitude drops a repeated insert_id for 7 days: past that, a resend
# would count the event twice, and the row has nothing left to do.
KEEP_FOR = timedelta(days=7)


@dataclass(frozen=True)
class SweepResult:
    queued: int
    purged: int
