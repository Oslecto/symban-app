from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.boards.models import Board
from apps.workspaces.models import Workspace


class Agent(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="agents")
    # K57: an agent belongs to one board, whose playbook it follows. Always a
    # board of `workspace`: the database checks it with the composite foreign
    # key `agent_board_in_its_workspace` (agents 0012, raw SQL: Django has no
    # composite foreign keys). The workspace stays because credentials and
    # webhooks are still per workspace (K31).
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="agents")
    name = models.CharField(max_length=40)
    # One of AgentColor (domain): a palette key such as "indigo", not a hex.
    color = models.CharField(max_length=7)
    # Where dispatches are POSTed (#26); "" = no webhook. Validated by
    # normalize_webhook_url (domain), not by the field.
    webhook_url = models.CharField(max_length=500, blank=True, default="")
    # HMAC-SHA256 signing secret, stored raw because signing needs it (unlike
    # the MCP token, which is only ever compared). "" = not issued yet.
    webhook_secret = models.CharField(max_length=64, blank=True, default="")
    # Sent as is in the Authorization header of every delivery, for receivers
    # that demand their own credential (#118). A secret like webhook_secret:
    # write-only, never shown back. "" = no header. Validated by
    # normalize_webhook_authorization (domain).
    webhook_authorization = models.CharField(max_length=1000, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    # Counts the changes published to a workspace webhook (K31.5.2): with
    # the event and the id it makes their stable event_id. Bumped by the
    # use case that changes the row, in its transaction; never decreases.
    revision = models.PositiveIntegerField(default=0)
    # K109: an archived agent is retired, not deleted, so its history keeps
    # its name. It leaves the lists, cannot be assigned or act (as_agent),
    # and its token stops authenticating without being revoked. Null =
    # active; restoring sets it back to null. Its name stays reserved on
    # the board (the unique constraint below ignores this field).
    archived_at = models.DateTimeField(null=True, blank=True)
    # K219: the profile image, stored at avatars/<image_id>.webp
    # (domain.images.avatar_key). A new random id per upload, so its URL
    # can be cached for good. Null = no image: initials and color.
    image_id = models.UUIDField(null=True, blank=True, unique=True)

    class Meta:
        ordering = ["name"]
        # Same rule as boards: "Coder" and "coder" would be the same agent to
        # a person picking an assignee. Per board since K57.3: two boards may
        # each have their "Claude", and the board tells them apart.
        constraints = [
            models.UniqueConstraint("board", Lower("name"), name="unique_agent_name_ci_per_board"),
        ]

    def __str__(self) -> str:
        return self.name


class AgentToken(models.Model):
    """An agent's MCP token. Only its hash is stored (see domain/tokens.py)."""

    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="tokens")
    prefix = models.CharField(max_length=16)
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        # Regenerating revokes the previous token, so an agent has at most one
        # that works. Revoked rows stay as a record of past tokens.
        constraints = [
            models.UniqueConstraint(
                fields=["agent"],
                condition=models.Q(revoked_at__isnull=True),
                name="one_active_token_per_agent",
            )
        ]

    def __str__(self) -> str:
        return f"{self.prefix}… ({self.agent})"


class WorkspaceToken(models.Model):
    """A workspace-scoped MCP credential (K31.1): authenticates a workspace,
    not an agent, so one MCP connection can serve several agents. A workspace
    may hold many at once, one per connection; each is revoked on its own.

    Two kinds (K107, D1):
    - `static`: a token a person issued and pasted into the client. Only its
      hash is stored, as for AgentToken (domain/tokens.py); it can be rotated.
    - `oauth`: a connection a person approved for an OAuth client
      (`oauth_application`, a django-oauth-toolkit Application). It has no
      token of its own: the client's access and refresh tokens live in the
      toolkit's tables (hashed), rotate every hour, and resolve to this row
      through (application, approving person). The row is what stays: it
      keys MCP events (D4) and is what a person revokes.

    Revoked rows stay: with `created_by` / `revoked_by` they are the audit
    of who issued (or approved) and who revoked each credential (the
    off-task audit trail is #100).
    """

    class Kind(models.TextChoices):
        STATIC = "static", "Static token"
        OAUTH = "oauth", "OAuth connection"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="mcp_tokens")
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.STATIC)
    # For people telling connections apart ("Claude desktop"); optional.
    # Validated by normalize_token_label (domain). For an OAuth connection,
    # the client's name.
    label = models.CharField(max_length=40, blank=True, default="")
    prefix = models.CharField(max_length=16, null=True, blank=True)
    token_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    # PROTECT: deleting a client must not erase the audit row of who
    # approved it (nor the events it keys); the DCR cleanup only deletes
    # clients that never got a connection.
    oauth_application = models.ForeignKey(
        settings.OAUTH2_PROVIDER_APPLICATION_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            # A static token is its hash; an OAuth connection has none and
            # names its client. Nothing in between can be stored.
            models.CheckConstraint(
                condition=(
                    models.Q(
                        kind="static",
                        prefix__isnull=False,
                        token_hash__isnull=False,
                        oauth_application__isnull=True,
                    )
                    | models.Q(
                        kind="oauth",
                        prefix__isnull=True,
                        token_hash__isnull=True,
                        oauth_application__isnull=False,
                    )
                ),
                name="workspace_token_kind_shape",
            ),
            # One live connection per (client, person): approving the same
            # client again reuses it, and an access token resolves to exactly
            # one row.
            models.UniqueConstraint(
                fields=["oauth_application", "created_by"],
                condition=models.Q(kind="oauth", revoked_at__isnull=True),
                name="one_active_oauth_connection_per_client_and_person",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.prefix or self.label}… ({self.workspace})"


class ProcessedEvent(models.Model):
    """A state-changing MCP call already applied, keyed by its owner and
    event_id.

    Written before the effect, in the same transaction (CLAUDE.md,
    "Idempotency"): the unique constraint makes a replay, even a concurrent
    one, find the row instead of applying the effect twice. `result` holds
    what the first call answered, so a replay can answer the same.

    The owner is the acting agent, or, for a workspace token's write made
    without `as_agent` (K65), that token: exactly one of the two, checked by
    the database. Each owner has its own unique constraint, so the same
    event_id under an agent and under a token are two events.

    Operations (docs/mcp.md, K65): reversing agents 0013 needs the rows
    owned by a workspace token deleted first; a new constraint on this
    table goes in `NOT VALID`, then `VALIDATE` in a separate step.
    """

    agent = models.ForeignKey(Agent, null=True, on_delete=models.CASCADE, related_name="+")
    workspace_token = models.ForeignKey(
        WorkspaceToken, null=True, on_delete=models.CASCADE, related_name="+"
    )
    event_id = models.CharField(max_length=100)
    # The tool that spent the event_id (K431), so a replay from another tool
    # is refused instead of answered with this one's result. Blank on the
    # rows written before it, which are answered as before.
    action = models.CharField(max_length=50, db_default="", default="")
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["agent", "event_id"], name="unique_event_per_agent"),
            models.UniqueConstraint(
                fields=["workspace_token", "event_id"],
                condition=models.Q(workspace_token__isnull=False),
                name="unique_event_per_workspace_token",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(agent__isnull=False, workspace_token__isnull=True)
                    | models.Q(agent__isnull=True, workspace_token__isnull=False)
                ),
                name="processed_event_has_one_owner",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.event_id} ({self.agent or self.workspace_token})"
