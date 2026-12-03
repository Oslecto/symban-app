"""Inbound deliveries (ADR-002, K134.3): the limits the endpoint enforces,
how a delivery is keyed for deduplication, and what is kept of it."""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from apps.integrations.domain.entities import Preview
from apps.integrations.domain.exceptions import DeliveryNotJson, InvalidSamplePayload
from apps.integrations.domain.json_text import as_text
from apps.integrations.domain.rules import Action, Triggered
from apps.integrations.domain.templates import value_at
from apps.integrations.domain.validators import MAX_SAMPLE_PAYLOAD_BYTES, parse_sample_payload
from apps.integrations.domain.verification import Signing

# ADR-002, item 5. The body limit is the sample's: a preview and a delivery
# accept the same payloads.
MAX_BODY_BYTES = MAX_SAMPLE_PAYLOAD_BYTES
# Counts authenticated deliveries only, checked after the signature: a
# sender without the secret can never use up the provider's budget (review
# of #222). Rejected ones have their own cap, which only stops logging them.
MAX_DELIVERIES_PER_WINDOW = 60
MAX_REJECTED_PER_WINDOW = 60
RATE_WINDOW = timedelta(minutes=1)
RETRY_AFTER_SECONDS = 60
# Mirrors IntegrationDelivery.key and .reason.
MAX_DELIVERY_KEY_LENGTH = 100
MAX_REASON_LENGTH = 200
# The log a person reads (K134, decision 4): the body-hash dedupe window is
# this retention too.
KEEP_DELIVERIES_FOR = timedelta(days=7)
KEEP_REJECTED = 50

_HASH_PREFIX = "sha256:"
# Why an accepted delivery was not applied: its integration was turned off
# before the worker ran.
TURNED_OFF = "The integration was turned off before this delivery was applied."
# ... or its board was archived (K157.3): it then acts as turned off.
BOARD_ARCHIVED = "The board was archived before this delivery was applied."


class DeliveryStatus(StrEnum):
    RECEIVED = "received"  # accepted, waiting for the worker
    APPLIED = "applied"
    IGNORED = "ignored"  # accepted, but its rules or its group's task say do nothing
    FAILED = "failed"  # accepted, but its task change was refused
    REJECTED = "rejected"  # refused at the door (bad signature, bad body)


@dataclass(frozen=True)
class Extracted:
    """All a delivery keeps of its body until it is applied (ADR-002,
    item 4): the task's title, description and "Group by" key, and the
    action it triggers with the action value it carried (K134.4)."""

    title: str
    description: str
    group: str
    action: Action = Action.CREATE
    event: str = ""
    # An email (K136): the sender's address, for the log's "Allow sender",
    # and Resend's id of the email, which the worker reads its body by.
    sender: str = ""
    email_id: str = ""
    # A move rule's column (K326.4).
    move_to: int | None = None

    @classmethod
    def of(cls, preview: Preview, triggered: Triggered) -> "Extracted":
        return cls(
            preview.title,
            preview.description,
            preview.group,
            triggered.action,
            triggered.event,
            move_to=triggered.move_to,
        )

    @classmethod
    def from_json(cls, data: dict[str, str]) -> "Extracted":
        # A delivery accepted before K134.4 has no action: it creates.
        return cls(
            data["title"],
            data["description"],
            data["group"],
            Action(data.get("action", Action.CREATE)),
            data.get("event", ""),
            data.get("sender", ""),
            data.get("email_id", ""),
            int(data["move_to"]) if "move_to" in data else None,
        )

    def to_json(self) -> dict[str, str]:
        kept = {
            "title": self.title,
            "description": self.description,
            "group": self.group,
            "action": self.action.value,
            "event": self.event,
        }
        # Only an email's delivery has them: a webhook's row keeps its shape.
        email = {"sender": self.sender, "email_id": self.email_id}
        # Only a move's delivery has it, as text like the rest of the row.
        move = {} if self.move_to is None else {"move_to": str(self.move_to)}
        return kept | {name: value for name, value in email.items() if value} | move


def provided_delivery_id(signing: Signing, headers: Mapping[str, str], payload: object) -> str:
    """The provider's own id of a delivery, from the header or the body
    path its preset names; empty when it sent none."""
    if signing.delivery_id_header:
        return headers.get(signing.delivery_id_header, "")
    found = value_at(payload, signing.delivery_id_path)
    return "" if found is None else as_text(found)


def is_json_content_type(value: str) -> bool:
    """`application/json`, with or without parameters (charset)."""
    return value.split(";", 1)[0].strip().lower() == "application/json"


def parse_delivery_body(body: bytes) -> object:
    """The body as JSON, through the sample's guard (K134.1: nesting deep
    enough to blow the parser's stack is refused, not a 500). Raises
    DeliveryNotJson."""
    try:
        return parse_sample_payload(body.decode("utf-8"))
    except (UnicodeDecodeError, InvalidSamplePayload) as exc:
        raise DeliveryNotJson() from exc


def delivery_key(provided: str, body: bytes) -> str:
    """What makes two deliveries the same one: the provider's delivery id
    when it sends one, else the body's hash (K134, decision 4). An id too
    long for the column is hashed, still unique per id."""
    provided = provided.strip()
    if len(provided) > MAX_DELIVERY_KEY_LENGTH:
        return _hashed(provided.encode())
    return provided or _hashed(body)


def failure_reason(error: Exception) -> str:
    """The reason a delivery failed, from our own domain error's message:
    never text from the request."""
    return str(error)[:MAX_REASON_LENGTH]


def not_assigned_note(error: Exception) -> str:
    """Why an applied delivery's task has no assignee: the task stays."""
    return f"Task created; not assigned: {error}"[:MAX_REASON_LENGTH]


def _hashed(data: bytes) -> str:
    return _HASH_PREFIX + hashlib.sha256(data).hexdigest()


class IngestOutcome(StrEnum):
    ACCEPTED = "accepted"  # recorded and queued for the worker
    DUPLICATE = "duplicate"  # a redelivery: nothing new happens


@dataclass(frozen=True)
class IncomingDelivery:
    """What the endpoint knows of a request before reading its body."""

    content_type: str
    content_length: int | None
    headers: Mapping[str, str]
