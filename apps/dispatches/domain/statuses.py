from enum import StrEnum


class DeliveryStatus(StrEnum):
    """Where one dispatch stands. pending → sending → delivered | failed, and
    sending → pending again when an attempt is retried later."""

    PENDING = "pending"
    SENDING = "sending"
    DELIVERED = "delivered"
    FAILED = "failed"


# Why a delivery of an archived board failed (K157.3): closed while
# pending, or picked up by the worker after the board was archived.
BOARD_ARCHIVED = "Not sent: the board was archived."
