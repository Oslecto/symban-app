"""Inviting a person to a workspace by email (K141.2, option B).

An invitation names an email and the role the person gets on accepting
(Member unless the owner picks Owner). Its link carries a token that is
never stored: the database keeps its hash, so the row alone cannot open
the link. The link works once and for INVITATION_LIFETIME; Resend makes
a new token (the old link stops working) and Revoke ends the invitation.

An owner invites a pasted list of addresses at once (K437), each with
the same role; every address gets its own outcome, so one bad address
never blocks the others.

The scope is the whole workspace. Per-board access (K142, option C) is
meant to add a scope next to this one, not to change it.

An owner and a workspace can each ask for only so many of these emails
per hour and per day. A new invite and a resend count the same: both
send the workspace name and the inviter's name from our domain.
"""

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import BlankInviteEmail, TooManyInviteEmails

INVITATION_LIFETIME = timedelta(days=7)


class InvitationStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REVOKED = "revoked"


class InvitationScope(StrEnum):
    """What accepting gives access to. Only the whole workspace today;
    K142 adds a board scope."""

    WORKSPACE = "workspace"


@dataclass(frozen=True)
class PendingInvitation:
    """An invitation as the Members page lists it."""

    id: int
    email: str
    role: Role
    expires_at: datetime
    expired: bool


# K437: one paste invites at most this many distinct addresses. The
# sending quota (K145) still counts each email; this only bounds the work
# of one request.
MAX_INVITES_PER_REQUEST = 50

# An address is_invite_email accepts (lowercase: split_invite_emails
# lowercases). The local part is RFC 5322's dot-atom, as in Django's
# EmailValidator; the host is its ASCII form, each label 1-63 characters.
_ATOM = r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_INVITE_EMAIL = re.compile(
    rf"(?=[^@]{{1,64}}@){_ATOM}(?:\.{_ATOM})*@(?:{_LABEL}\.)+(?:[a-z]{{2,63}}|xn--[a-z0-9]{{1,59}})",
    re.ASCII,
)
# The pieces of a pasted list, as it comes from a spreadsheet column, an
# email's To line ('"Lima, Ana" <ana@x.com>, Bia <bia@x.com>') or a typed
# list. One finditer pass; each alternative is a single character class
# that a failed attempt scans only up to the next quote or "<", so the
# whole paste is read in linear time (K437 review round 2: a regex whose
# name and spaces overlapped took 2.7 s on the form's 20k characters).
# email.utils' getaddresses reads names too, but splits on commas only and
# turns a field separated by spaces or semicolons into one empty address.
_PIECES = re.compile(
    r'(?P<quoted>"[^"]*")'  # a quoted display name (or a quoted address)
    r"|(?P<angle><[^<>]*>)"  # an address in angle brackets
    r"|(?P<separator>[,;\n\r])"  # ends an entry
    r"|[^\S\n\r]+"  # spaces and tabs, inside an entry or between two
    r"|(?P<word>[^\s,;]+)"
)
# What an email client wraps an address in ("<ana@x.com>", "'ana@x.com'").
_WRAPPERS = "<>\"'"


class InviteOutcome(StrEnum):
    """What inviting one address of a list did (K437)."""

    INVITED = "invited"
    MEMBER = "member"
    # A pending invitation is reported, not resent: pasting the same list
    # again must not email anyone twice. Resend on the list does that.
    PENDING = "pending"
    INVALID = "invalid"
    # The sending quota (K145) ran out before this address.
    LIMITED = "limited"


@dataclass(frozen=True)
class InviteResult:
    email: str
    outcome: InviteOutcome


def split_invite_emails(text: str) -> tuple[str, ...]:
    """The distinct addresses of a pasted list, in order, without the names
    before them, each trimmed of wrappers and lowercased: accounts are
    matched without case, and one pending invitation per address and
    workspace holds only if
    "Ana@x.com" and "ana@x.com" are the same. What is not an address stays
    in, for the result to name. Raises BlankInviteEmail or
    TooManyInviteEmails (past MAX_INVITES_PER_REQUEST)."""
    tokens = (entry.strip(_WRAPPERS).lower() for entry in _entries(text))
    emails = tuple(dict.fromkeys(token for token in tokens if token))
    if not emails:
        raise BlankInviteEmail()
    if len(emails) > MAX_INVITES_PER_REQUEST:
        raise TooManyInviteEmails(MAX_INVITES_PER_REQUEST)
    return emails


def _entries(text: str) -> Iterator[str]:
    """What a pasted list names, in order: each address, and each piece
    that is not one (for the result to report). Pieces without an "@" wait:
    the ones right before an <address> are its display name and are
    dropped; any other piece, separator or end lets them out."""
    names: list[str] = []
    for piece in _PIECES.finditer(text):
        kind, value = piece.lastgroup, piece.group()
        if kind == "angle":
            names.clear()
            yield value
        elif kind in ("quoted", "word") and "@" not in value:
            names.append(value)
        elif kind is not None:
            yield from names
            names.clear()
            if kind != "separator":
                yield value
    yield from names


def is_invite_email(email: str) -> bool:
    """Whether a normalised address can receive an invite: an ASCII
    dot-atom local part of up to 64 characters and a dotted ASCII host name
    (labels of letters, digits and inner hyphens; an alphabetic or punycode
    top-level label), 254 characters in all. Stricter than Django's
    EmailValidator, which the old single-address form used: no quoted local
    parts, IP literals, localhost or Unicode, which the email job would
    refuse later. An address that passes and does not exist only bounces."""
    return len(email) <= 254 and _INVITE_EMAIL.fullmatch(email) is not None


def classify_invites(
    emails: tuple[str, ...], *, members: frozenset[str], pending: frozenset[str]
) -> tuple[InviteResult, ...]:
    """What inviting each address would do: INVITED for the ones still to
    invite (the caller may turn them LIMITED), the rest as they stand."""
    return tuple(InviteResult(email, _outcome(email, members, pending)) for email in emails)


def group_invite_results(
    results: tuple[InviteResult, ...],
) -> tuple[tuple[InviteOutcome, tuple[str, ...]], ...]:
    """The addresses of each outcome, in the list's order, outcomes in
    InviteOutcome's order and only those some address had: one line per
    outcome on the page."""
    groups = (
        (outcome, tuple(r.email for r in results if r.outcome is outcome))
        for outcome in InviteOutcome
    )
    return tuple((outcome, emails) for outcome, emails in groups if emails)


def _outcome(email: str, members: frozenset[str], pending: frozenset[str]) -> InviteOutcome:
    if not is_invite_email(email):
        return InviteOutcome.INVALID
    if email in members:
        return InviteOutcome.MEMBER
    if email in pending:
        return InviteOutcome.PENDING
    return InviteOutcome.INVITED


def expires_at(sent_at: datetime) -> datetime:
    return sent_at + INVITATION_LIFETIME


def is_expired(expires: datetime, now: datetime) -> bool:
    return now >= expires


def hash_token(token: str) -> str:
    """What the database keeps of a token (and what the accept page looks
    up, K141.3). A plain SHA-256 is enough: the token is 256 random-looking
    bits, so there is nothing to brute-force, unlike a password."""
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class InvitationQuota:
    """How many invitation emails are allowed in the hour window and in
    the day window. The caller decides where those windows start."""

    per_hour: int
    per_day: int


@dataclass(frozen=True)
class InvitationSendCounts:
    """Invitation emails already asked for, this one not included."""

    owner_hour: int
    owner_day: int
    workspace_hour: int
    workspace_day: int


def quota_exceeded(
    counts: InvitationSendCounts, owner: InvitationQuota, workspace: InvitationQuota
) -> bool:
    """True when one more email would pass the owner's cap or the
    workspace's. At the cap is already too many."""
    return (
        counts.owner_hour >= owner.per_hour
        or counts.owner_day >= owner.per_day
        or counts.workspace_hour >= workspace.per_hour
        or counts.workspace_day >= workspace.per_day
    )


def idempotency_key(invitation_id: int, version: int) -> str:
    """The key Resend dedupes one invitation email by: the same for every
    send of one version of the token (replays included), new for each
    Resend, which is a new email with a new link."""
    return f"invitation/{invitation_id}/{version}"
