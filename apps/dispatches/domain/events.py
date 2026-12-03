from enum import StrEnum
from uuid import UUID, uuid5


class DispatchEvent(StrEnum):
    """Why Symban is calling the agent: the `event` field and the
    X-Symban-Event header. Triggers (#27) add theirs here.

    Only the wake-up events (WAKE_UP_EVENTS) ever reach an agent's own
    webhook; the business events below them go to an enabled workspace
    webhook only (K31.5.2), for its manager agent."""

    TASK_ASSIGNED = "task.assigned"
    TASK_ENTERED_TRIGGER_COLUMN = "task.entered_trigger_column"
    APPROVAL_ANSWERED = "approval.answered"
    # A comment or a description newly mentions the agent (K115.4).
    TASK_MENTIONED = "task.mentioned"
    TEST = "test"

    # Task events, each caused by one timeline entry (#9).
    TASK_CREATED = "task.created"
    TASK_EDITED = "task.edited"
    TASK_MOVED = "task.moved"
    TASK_ARCHIVED = "task.archived"
    TASK_UNARCHIVED = "task.unarchived"
    TASK_UNASSIGNED = "task.unassigned"
    COMMENT_ADDED = "comment.added"
    AGENT_STATUS_CHANGED = "agent.status_changed"
    APPROVAL_REQUESTED = "approval.requested"

    # Changes with no timeline entry yet (#100): boards, columns, agents and
    # credentials. Their payload carries a `change` instead of an activity.
    BOARD_CREATED = "board.created"
    BOARD_RENAMED = "board.renamed"
    BOARD_ARCHIVED = "board.archived"
    BOARD_UNARCHIVED = "board.unarchived"
    BOARD_COLUMNS_REORDERED = "board.columns_reordered"
    BOARD_FIELDS_CHANGED = "board.fields_changed"
    BOARD_WATCH_URL_ROTATED = "board.watch_url_rotated"
    # K395.6: the board's visibility or members changed (the Access page).
    BOARD_ACCESS_CHANGED = "board.access_changed"
    COLUMN_ADDED = "column.added"
    COLUMN_RENAMED = "column.renamed"
    COLUMN_REMOVED = "column.removed"
    COLUMN_TRIGGER_CHANGED = "column.trigger_changed"
    AGENT_CREATED = "agent.created"
    AGENT_UPDATED = "agent.updated"
    AGENT_ARCHIVED = "agent.archived"
    AGENT_UNARCHIVED = "agent.unarchived"
    AGENT_WEBHOOK_CHANGED = "agent.webhook_changed"
    AGENT_WEBHOOK_SECRET_ROTATED = "agent.webhook_secret_rotated"  # pragma: allowlist secret
    WORKSPACE_TOKEN_ISSUED = "workspace_token.issued"
    WORKSPACE_TOKEN_ROTATED = "workspace_token.rotated"
    WORKSPACE_TOKEN_REVOKED = "workspace_token.revoked"
    MEMBER_ROLE_CHANGED = "member.role_changed"
    MEMBER_REMOVED = "member.removed"
    INVITATION_SENT = "invitation.sent"
    INVITATION_RESENT = "invitation.resent"
    INVITATION_REVOKED = "invitation.revoked"
    INVITATION_ACCEPTED = "invitation.accepted"
    # K398.3: a team was created, renamed or deleted, or its people or
    # leaders changed (the Teams page only, ADR-001).
    TEAM_CHANGED = "team.changed"


# The events agents' own webhooks received before workspace webhooks
# existed (#27), and the mention (K115.4). With the workspace webhook off
# they still do; no other event is ever fanned out to agents (K31.5.2).
WAKE_UP_EVENTS = frozenset(
    {
        DispatchEvent.TASK_ASSIGNED,
        DispatchEvent.TASK_ENTERED_TRIGGER_COLUMN,
        DispatchEvent.APPROVAL_ANSWERED,
        DispatchEvent.TASK_MENTIONED,
    }
)


class SubjectKind(StrEnum):
    """What a change without a timeline entry is about."""

    BOARD = "board"
    COLUMN = "column"
    AGENT = "agent"
    WORKSPACE_TOKEN = "workspace_token"
    # A person's membership of the workspace (K141): its id is the
    # membership's, so a person who leaves and comes back starts a new
    # subject and never reuses an event_id.
    MEMBER = "member"
    # An invitation to the workspace (K141.2); its revision is the version
    # of its link, which every Resend moves on.
    INVITATION = "invitation"
    # A team of the workspace (K398.3); its revision is Team.revision.
    TEAM = "team"


# Fixed forever: event_id is a contract with receivers (see event_id).
_EVENT_NAMESPACE = UUID("6f1c2a8e-5b0d-4c39-9a57-31e4b8d0c512")


def event_id(event: DispatchEvent, activity_id: int) -> str:
    """The stable id of one business event: `event` caused by the timeline
    entry `activity_id`. A UUIDv5 of both, so the same event always gets the
    same id (a workspace webhook's dedupe key, and the receiver's), while
    each delivery of it keeps its own dispatch_id."""
    return str(uuid5(_EVENT_NAMESPACE, f"{event.value}:{activity_id}"))


def change_event_id(event: DispatchEvent, kind: SubjectKind, subject_id: int, revision: int) -> str:
    """The stable id of a change with no timeline entry: `event` on the
    subject at `revision`, the subject's change counter after the change
    (0 for one that happens once per subject: created, added, removed,
    issued, revoked). Committed once, so the same change always gets the
    same id, and a later change of the same kind gets another one even
    when it restores an earlier value. A different text shape than
    event_id's, so the two never collide."""
    return str(uuid5(_EVENT_NAMESPACE, f"{event.value}:{kind.value}:{subject_id}@{revision}"))
