from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.agents.models import Agent, WorkspaceToken
from apps.boards.models import Board, BoardField, Column
from apps.integrations.models import Integration
from apps.workspaces.models import Workspace

# Mirrors AgentStatus (domain), pinned by test_models.py.
AGENT_STATUSES = ("none", "working", "stopped", "error")
# Mirrors the tag palette (domain), pinned by test_models.py. Keys, not hex.
TAG_COLORS = (
    "violet",
    "red",
    "amber",
    "green",
    "teal",
    "blue",
    "indigo",
    "pink",
    "orange",
    "slate",
)


class Task(models.Model):
    column = models.ForeignKey(Column, on_delete=models.CASCADE, related_name="tasks")
    # K68: always the column's board, so the key can be unique per board.
    # The database checks it with the composite foreign key
    # `task_board_is_its_columns` (tasks 0011, raw SQL: Django has none),
    # so the two fields cannot disagree.
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="tasks")
    # K68: "K72", or "K72.1" for a subtask created under K72; given by
    # create_task, never changed. `next_child_number` is this task's
    # counter for the subtasks created under it.
    key = models.CharField(max_length=40)
    next_child_number = models.PositiveIntegerField(default=1)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    # 0-based, contiguous among the column's tasks on the board. Deferred so
    # a move can shift positions inside one transaction. None while archived
    # (#20): the task keeps its column but leaves its order, so a drag's
    # index among the visible cards is the position. NULLs never clash in
    # the unique constraint.
    position = models.PositiveIntegerField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # K54: a subtask's parent, a task of the same board, one level deep. The
    # domain checks both rules (subtasks.check_parent) under row locks; the
    # database can only rule out a task being its own parent.
    parent = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="subtasks"
    )
    # K54.2: the parent whose archiving archived this subtask too, so
    # restoring that parent brings back these and not the ones archived
    # before it. Only set while archived.
    archived_with = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # K158: the board's tags on this task. TaskTag.board is the task's board,
    # and the database requires the tag's board to be that same one
    # (tasktag_tag_board, tasks 0019).
    # Model, Model: Tag and TaskTag are defined below, and django-stubs
    # cannot infer the through model from the string reference.
    tags: "models.ManyToManyField[models.Model, models.Model]" = models.ManyToManyField(
        "Tag", through="TaskTag", related_name="tasks", blank=True
    )

    class Meta:
        ordering = ["column", "position"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(parent=models.F("pk")), name="task_is_not_its_own_parent"
            ),
            models.CheckConstraint(
                condition=models.Q(archived_with__isnull=True)
                | models.Q(archived_at__isnull=False),
                name="archived_with_only_while_archived",
            ),
            models.UniqueConstraint(
                fields=["column", "position"],
                name="unique_task_position_per_column",
                deferrable=models.Deferrable.DEFERRED,
            ),
            models.UniqueConstraint(fields=["board", "key"], name="unique_task_key_per_board"),
            # What TaskTag's composite foreign key points at (K158): a link's
            # board is the task's board.
            models.UniqueConstraint(fields=["id", "board"], name="unique_task_id_board"),
            models.CheckConstraint(
                condition=models.Q(archived_at__isnull=True, position__isnull=False)
                | models.Q(archived_at__isnull=False, position__isnull=True),
                name="archived_task_has_no_position",
            ),
        ]

    def __str__(self) -> str:
        return self.title


class TaskAssignee(models.Model):
    """A person or an agent assigned to a task.

    The agent's status lives here, per task and agent (K1.3): two agents on
    one task each have their own, and unassigning drops it with the row.
    """

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="assignees")
    person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    agent = models.ForeignKey(
        Agent, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    agent_status = models.CharField(
        max_length=10, choices=[(s, s) for s in AGENT_STATUSES], default="none"
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    # When agent_status last changed (K70), written only by a real change,
    # with its "status_changed" entry. Null until then: the status is the
    # one it got on assignment, so it reads as assigned_at. Always null for
    # people.
    agent_status_changed_at = models.DateTimeField(null=True, blank=True)
    # K240: the workspace token or OAuth connection the current status was
    # set through, so the board can say whose connection runs the agent.
    # Written with every real change of agent_status (null when an agent
    # token, a person or the system changed it); null on rows from before
    # K240 until their next change. SET_NULL: a deleted credential only
    # loses the "via".
    agent_status_via = models.ForeignKey(
        WorkspaceToken,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ["task", "assigned_at", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(person__isnull=False, agent__isnull=True)
                    | models.Q(person__isnull=True, agent__isnull=False)
                ),
                name="assignee_is_a_person_or_an_agent",
            ),
            models.CheckConstraint(
                condition=models.Q(agent__isnull=False) | models.Q(agent_status="none"),
                name="person_assignee_has_no_status",
            ),
            models.CheckConstraint(
                condition=models.Q(agent__isnull=False)
                | models.Q(agent_status_changed_at__isnull=True),
                name="person_assignee_has_no_status_change",
            ),
            models.CheckConstraint(
                condition=models.Q(agent__isnull=False) | models.Q(agent_status_via__isnull=True),
                name="person_assignee_has_no_status_via",
            ),
            models.CheckConstraint(
                condition=models.Q(agent_status__in=AGENT_STATUSES),
                name="assignee_agent_status_is_known",
            ),
            models.UniqueConstraint(fields=["task", "person"], name="unique_person_per_task"),
            models.UniqueConstraint(fields=["task", "agent"], name="unique_agent_per_task"),
        ]

    def __str__(self) -> str:
        return f"{self.person or self.agent} on {self.task}"


# Mirrors ApprovalState (domain), pinned by test_models.py.
APPROVAL_STATES = ("open", "approved", "replied", "superseded", "withdrawn")


class ApprovalRequest(models.Model):
    """An agent asking a human before it goes on (#22). The task is 'Waiting
    on you' while it has an open one; that is derived, not an agent status."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="approval_requests")
    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="+")
    question = models.TextField()
    action_label = models.CharField(max_length=40, default="Approve")
    state = models.CharField(
        max_length=10, choices=[(s, s) for s in APPROVAL_STATES], default="open"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # Filled once, when a person or another agent answers (#23). SET_NULL
    # keeps the request (and its history) if the answerer is deleted.
    answer = models.TextField(blank=True, default="")
    answered_by_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    answered_by_agent = models.ForeignKey(
        Agent, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    answered_at = models.DateTimeField(null=True, blank=True)
    # K269: the labels an agent offers (domain/approvals.py), the first
    # being the recommended one; empty for a plain yes/reply request.
    # `choices` are the keys ("A", "C") an approval chose.
    # db_default (K281): the release before 0023 keeps inserting rows during
    # the deploy without naming these columns.
    options = models.JSONField(default=list, db_default=[], blank=True)
    multiple = models.BooleanField(default=False, db_default=False)
    choices = models.JSONField(default=list, db_default=[], blank=True)

    # K413: the one person the agent asked; None asks anyone who opens the
    # board. Whether they still can answer is read each time (they may
    # leave the workspace or the board): one who cannot counts as anyone.
    # SET_NULL: a deleted person leaves a request for anyone.
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["task", "created_at", "pk"]
        constraints = [
            # K1.2: at most one open request per task. Closed ones pile up as
            # history. Superseding closes the old one before inserting the
            # new, in one transaction, so this holds even under a race.
            models.UniqueConstraint(
                fields=["task"],
                condition=models.Q(state="open"),
                name="one_open_approval_request_per_task",
            ),
            models.CheckConstraint(
                condition=models.Q(state__in=APPROVAL_STATES),
                name="approval_request_state_is_known",
            ),
            models.CheckConstraint(
                condition=models.Q(answered_by_person__isnull=True)
                | models.Q(answered_by_agent__isnull=True),
                name="approval_answered_by_one_actor",
            ),
            models.CheckConstraint(
                condition=models.Q(state__in=("approved", "replied"))
                | models.Q(answered_by_person__isnull=True, answered_by_agent__isnull=True),
                name="approval_answerer_only_when_answered",
            ),
            models.CheckConstraint(
                condition=~models.Q(state="replied") | ~models.Q(answer=""),
                name="approval_reply_has_text",
            ),
            models.CheckConstraint(
                condition=models.Q(multiple=False) | ~models.Q(options=[]),
                name="approval_multiple_needs_options",
            ),
            models.CheckConstraint(
                condition=models.Q(state="approved") | models.Q(choices=[]),
                name="approval_choices_only_when_approved",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.question[:40]} ({self.state})"


# Mirror ActivityKind (domain) and who can act, pinned by test_models.py.
ACTIVITY_KINDS = (
    "created",
    "moved",
    "edited",
    "assigned",
    "unassigned",
    "status_changed",
    "comment",
    "approval_requested",
    "approved",
    "replied",
    "archived",
    "unarchived",
    "attached",
    "attachment_removed",
    "approval_withdrawn",
)
# Mirror ActorKind (apps/agents/domain/actors.py), pinned by test_models.py,
# plus the system, which acts when nobody did.
ACTOR_KINDS = ("person", "agent", "integration", "system")


class Activity(models.Model):
    """One entry of a task's timeline (#9), written by the use case that
    made the change, in its transaction. What `text` and `payload` hold per
    kind is documented in apps/tasks/domain/activity.py.

    `actor_kind` says who acted even after the person, agent or integration
    is deleted: SET_NULL keeps the history and the entry reads "deleted
    person". An integration acts for its inbound deliveries (ADR-002,
    K134.2). The system acts when nobody did (a webhook that kept failing).
    """

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="activities")
    kind = models.CharField(max_length=20, choices=[(k, k) for k in ACTIVITY_KINDS])
    actor_kind = models.CharField(max_length=20, choices=[(k, k) for k in ACTOR_KINDS])
    actor_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    actor_agent = models.ForeignKey(
        Agent, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    actor_integration = models.ForeignKey(
        Integration, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    text = models.TextField(blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["task", "created_at", "pk"]
        # The timeline reads one task's newest entries first.
        indexes = [models.Index(fields=["task", "-created_at", "-id"], name="activity_timeline")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=ACTIVITY_KINDS), name="activity_kind_is_known"
            ),
            models.CheckConstraint(
                condition=models.Q(actor_kind__in=ACTOR_KINDS),
                name="activity_actor_kind_is_known",
            ),
            # The FKs of the other kinds are always empty; the own one may be
            # empty too, once its person, agent or integration is deleted.
            # Added NOT VALID, then validated (tasks 0015/0016, K134.2).
            models.CheckConstraint(
                condition=models.Q(
                    actor_kind="person",
                    actor_agent__isnull=True,
                    actor_integration__isnull=True,
                )
                | models.Q(
                    actor_kind="agent",
                    actor_person__isnull=True,
                    actor_integration__isnull=True,
                )
                | models.Q(
                    actor_kind="integration",
                    actor_person__isnull=True,
                    actor_agent__isnull=True,
                )
                | models.Q(
                    actor_kind="system",
                    actor_person__isnull=True,
                    actor_agent__isnull=True,
                    actor_integration__isnull=True,
                ),
                name="activity_actor_matches_kind",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} on {self.task_id}"


UPLOADER_KINDS = ("person", "agent", "integration")


class Attachment(models.Model):
    """A file attached to a task (K85). The bytes live in the "attachments"
    storage under `storage_key`, never under the filename.

    The id is a random UUID, chosen by the use case before the bytes are
    stored (the key holds it), so a download link cannot be guessed.
    `workspace` is the task's, kept for the key and for the access check.
    Removal is logical (`removed_at`); the bytes stay until the purge (K92).
    `uploaded_by_kind` says who uploaded even after that person, agent or
    integration is deleted, as Activity does. An integration uploads only
    an email's files (K136.2).
    """

    id = models.UUIDField(primary_key=True, editable=False)
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="attachments")
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="+")
    filename = models.CharField(max_length=200)
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    storage_key = models.CharField(max_length=200, unique=True)
    uploaded_by_kind = models.CharField(max_length=20, choices=[(k, k) for k in UPLOADER_KINDS])
    uploaded_by_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    uploaded_by_agent = models.ForeignKey(
        Agent, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    uploaded_by_integration = models.ForeignKey(
        Integration, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["task", "created_at", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(uploaded_by_kind__in=UPLOADER_KINDS),
                name="attachment_uploader_kind_is_known",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    uploaded_by_kind="person",
                    uploaded_by_agent__isnull=True,
                    uploaded_by_integration__isnull=True,
                )
                | models.Q(
                    uploaded_by_kind="agent",
                    uploaded_by_person__isnull=True,
                    uploaded_by_integration__isnull=True,
                )
                | models.Q(
                    uploaded_by_kind="integration",
                    uploaded_by_person__isnull=True,
                    uploaded_by_agent__isnull=True,
                ),
                name="attachment_uploader_matches_kind",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.filename} on {self.task_id}"


def _at_most_one_creator(person: str, agent: str) -> models.Q:
    return ~models.Q(**{f"{person}__isnull": False, f"{agent}__isnull": False})


class Tag(models.Model):
    """A label on one board (K158). `color` is a palette key, `position` is
    creation order, and the name is unique on the board ignoring case."""

    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="tags")
    name = models.CharField(max_length=32)
    color = models.CharField(max_length=16)
    position = models.PositiveIntegerField()
    created_by_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_by_agent = models.ForeignKey(
        Agent, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["board", "position", "pk"]
        constraints = [
            models.UniqueConstraint("board", Lower("name"), name="unique_tag_name_ci_per_board"),
            models.UniqueConstraint(
                fields=["board", "position"], name="unique_tag_position_per_board"
            ),
            # What TaskTag's composite foreign key points at.
            models.UniqueConstraint(fields=["id", "board"], name="unique_tag_id_board"),
            models.CheckConstraint(
                condition=models.Q(color__in=TAG_COLORS), name="tag_color_is_palette_key"
            ),
            models.CheckConstraint(condition=~models.Q(name=""), name="tag_name_is_not_empty"),
            models.CheckConstraint(
                condition=_at_most_one_creator("created_by_person", "created_by_agent"),
                name="tag_created_by_at_most_one",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class TaskTag(models.Model):
    """One tag on one task. `board` is the task's board; the database
    rejects a tag from any other (tasktag_tag_board)."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="task_tags")
    tag = models.ForeignKey(Tag, on_delete=models.CASCADE, related_name="task_tags")
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="+")
    created_by_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_by_agent = models.ForeignKey(
        Agent, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task", "tag"], name="unique_tag_per_task"),
            models.CheckConstraint(
                condition=_at_most_one_creator("created_by_person", "created_by_agent"),
                name="task_tag_created_by_at_most_one",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.tag_id} on {self.task_id}"


class TaskDependency(models.Model):
    """K212: `task` depends on `depends_on`, a task of the same board; it
    should only be picked up once that one is done. The same-board, parent
    and cycle rules are the domain's (dependencies.check_dependency),
    checked while the board's dependencies are locked; the database rules
    out a task depending on itself and the same pair twice."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="dependency_links")
    depends_on = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="dependent_links")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["task", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["task", "depends_on"], name="unique_task_dependency"),
            models.CheckConstraint(
                condition=~models.Q(task=models.F("depends_on")),
                name="task_does_not_depend_on_itself",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.task_id} depends on {self.depends_on_id}"


class TaskFieldValue(models.Model):
    """What a task fills in for one of its board's card fields (K257.2),
    stored as text in the canonical form of the field's type (the domain's
    field_values.parse_value). A cleared value is no row, never an empty
    one. A field archived keeps its values, which come back with it; the
    field is always one of the task's board (the use case looks it up
    there)."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="field_values")
    field = models.ForeignKey(BoardField, on_delete=models.CASCADE, related_name="+")
    value = models.TextField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task", "field"], name="unique_task_field_value"),
            models.CheckConstraint(
                condition=~models.Q(value=""), name="task_field_value_not_empty"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.field_id} of {self.task_id}"


# Mirrors CredentialKind (agents domain), pinned by test_models.py.
CREDENTIAL_KINDS = ("agent_token", "workspace_token", "oauth")


class UploadLink(models.Model):
    """A one-use link to attach a file to a task (K434), issued over MCP by
    create_upload_link and spent by POST /upload/<token>.

    Only the token's SHA-256 is kept (`token_digest`); the token itself is
    derived from the id (domain/upload_links.py). `agent` is who the file is
    attached as. The credential that asked for it (`credential_kind`,
    `credential_id`, and the person or agent token's agent it reaches with)
    is kept so the upload is checked and recorded as that MCP call would
    be: the task must still be on a board it reaches. `used_at` is set once,
    by a compare-and-set, with the attachment it made.
    """

    id = models.UUIDField(primary_key=True, editable=False)
    token_digest = models.CharField(max_length=64, unique=True)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="+")
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="+")
    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="+")
    credential_kind = models.CharField(max_length=20, choices=[(k, k) for k in CREDENTIAL_KINDS])
    credential_id = models.PositiveBigIntegerField()
    credential_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    credential_agent = models.ForeignKey(
        Agent, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    attachment = models.ForeignKey(
        Attachment, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(credential_kind__in=CREDENTIAL_KINDS),
                name="upload_link_credential_kind_is_known",
            ),
        ]

    def __str__(self) -> str:
        return f"upload link for {self.task_id}"
