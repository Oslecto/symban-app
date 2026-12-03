from enum import StrEnum


class WebhookHealth(StrEnum):
    """How a workspace webhook's last delivery attempt went: unknown before
    the first, healthy after a 2xx, failing after any other outcome (a retry
    included). Only ever about the endpoint: an agent's status on a task
    never follows it."""

    UNKNOWN = "unknown"
    HEALTHY = "healthy"
    FAILING = "failing"
