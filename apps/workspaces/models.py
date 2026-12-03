from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

# Mirror Role (domain/entities.py) and the invitation enums
# (domain/invitations.py), pinned by test_models.py.
ROLES = ("owner", "member")
INVITATION_STATUSES = ("pending", "accepted", "revoked")
INVITATION_SCOPES = ("workspace",)


class Workspace(models.Model):
    name = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Membership(models.Model):
    # One workspace per person for the MVP (#5): a unique user makes "the
    # person's workspace" well defined and lets provisioning rely on the DB
    # instead of a check-then-insert. Multiple workspaces = drop the unique.
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="membership"
    )
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="memberships")
    joined_at = models.DateTimeField(auto_now_add=True)
    # Workspace-wide (K141). Per-board access (K142) is meant to be a
    # separate grant next to this row, not another value here.
    # No Python default: every insert names the role (a personal
    # workspace's creator is its owner, an invited person gets the
    # invitation's role). db_default was "owner" for the K141.1 deploy
    # (migration 0002: existing members became owners, and the previous
    # release's inserts during that deploy too); since K141.2 (0003) it is
    # "member", so a row that ever skips the role gets the least access.
    role = models.CharField(max_length=10, choices=[(r, r) for r in ROLES], db_default="member")
    # Counts published role changes, for the webhook event_id (K31.5.2).
    revision = models.PositiveIntegerField(default=0, db_default=0)
    # K219.3: the person's photo in this workspace, stored at
    # avatars/<image_id>.webp (the same storage as the agents' images).
    image_id = models.UUIDField(null=True, blank=True, unique=True)
    # K115.5: the id of the newest timeline entry mentioning the person that
    # their Mentions panel showed when they last opened it; null = never
    # opened. An id, not a foreign key: the cursor only compares ids and
    # must not go when the entry's task is deleted.
    mentions_seen_until = models.PositiveBigIntegerField(null=True, blank=True)
    # K232: browser notifications for mentions and approval requests, and a
    # sound with them. Mirror DEFAULT_PREFERENCES (accounts/domain/
    # notifications.py), pinned by its use case test. db_default too, so the
    # previous release's inserts during the deploy get the same values.
    notify_browser = models.BooleanField(default=False, db_default=False)
    notify_sound = models.BooleanField(default=True, db_default=True)

    def __str__(self) -> str:
        return f"{self.user} in {self.workspace}"


class Invitation(models.Model):
    """An invitation to join a workspace by email (K141.2).

    The link's token is never stored. `token_salt` is random per version
    and the token is an HMAC of it under SECRET_KEY, so the worker can
    rebuild the same link on every retry (Resend dedupes by the version's
    key only when the payload is the same) while the row alone, without
    the secret, cannot open it. `token_hash` is what the accept page looks
    up (K141.3). Resend makes a new version: new salt, new hash, a fresh
    expiry; the old link stops working.

    `sent_version` is the last version whose email a worker claimed
    (compare-and-set), so a replayed job sends nothing.
    """

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="invitations")
    # Normalised (domain.invitations.split_invite_emails).
    email = models.CharField(max_length=254)
    role = models.CharField(max_length=10, choices=[(r, r) for r in ROLES])
    scope = models.CharField(
        max_length=10, choices=[(s, s) for s in INVITATION_SCOPES], default="workspace"
    )
    status = models.CharField(
        max_length=10, choices=[(s, s) for s in INVITATION_STATUSES], default="pending"
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    token_salt = models.CharField(max_length=64)
    token_hash = models.CharField(max_length=64, unique=True)
    version = models.PositiveIntegerField(default=1)
    sent_version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        constraints = [
            # Inviting an address again resends its pending invitation
            # instead of making a second one.
            models.UniqueConstraint(
                fields=["workspace", "email"],
                condition=models.Q(status="pending"),
                name="workspaces_invitation_one_pending",
            ),
        ]

    def __str__(self) -> str:
        return f"Invitation {self.pk} to workspace {self.workspace_id}"


class InvitationSend(models.Model):
    """One invitation email an owner asked to send (a new invite or a
    resend, K145). The rate limit counts these rows. It does not store
    the address. Rows stay: the day window still reads yesterday's."""

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="+")
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["workspace", "-created_at"], name="workspaces_invitesend_ws"),
            models.Index(fields=["invited_by", "-created_at"], name="workspaces_invitesend_by"),
        ]

    def __str__(self) -> str:
        return f"Invitation send {self.pk} for workspace {self.workspace_id}"


class PendingSignup(models.Model):
    """One sign-up someone asked for on the public page (K166.1).

    The page writes one row for every request that passes the bot check and
    the rate limits, whether or not the address has an account, and queues
    its id: the same work in every case. The worker decides what the email
    says (the link, or "you already have an account"), claiming the row
    with a compare-and-set on `sent_at`. The link's token is an HMAC, under
    SECRET_KEY, of `token_salt`: retries rebuild the same link, and the row
    alone does not open it. Only its hash is stored. Opening the link sets
    `used_at` (compare-and-set: once). Rows are purged daily once expired.
    """

    # Normalised (accounts.domain.email_change.normalize_login_email).
    email = models.CharField(max_length=254)
    token_salt = models.CharField(max_length=64)
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    sent_at = models.DateTimeField(null=True, blank=True)
    used_at = models.DateTimeField(null=True, blank=True)
    # K208: the visitor's device cookie (K207) when they asked, for the
    # signup_completed event: the emailed link often opens in another
    # browser. Empty when there was none or the browser opted out.
    device_id = models.CharField(max_length=36, blank=True, default="")

    class Meta:
        indexes = [models.Index(fields=["expires_at"], name="workspaces_signup_expires")]

    def __str__(self) -> str:
        return f"Pending signup {self.pk}"


class Team(models.Model):
    """A group of people of a workspace (K398). A board may belong to one
    (Board.team): its people open the board when its visibility is Team,
    and its leaders open every board of the team. A person may be in
    several teams; a team may have several leaders, or none."""

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="teams")
    name = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)
    # Counts the changes published to a workspace webhook (team.changed,
    # K398.3), as Board.revision does: with the event and the id it makes
    # their stable event_id. Bumped in the changing transaction.
    revision = models.PositiveIntegerField(default=0, db_default=0)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                "workspace", Lower("name"), name="unique_team_name_ci_per_workspace"
            ),
            # What a board's composite foreign key points at (boards 0016):
            # a board's team is a team of the board's workspace.
            models.UniqueConstraint(fields=["id", "workspace"], name="unique_team_id_workspace"),
        ]

    def __str__(self) -> str:
        return self.name


class TeamMember(models.Model):
    """A person in a team (K398); `is_leader` marks its leaders."""

    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="members")
    person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="team_memberships"
    )
    # db_default as well (K281), though the table is new: one rule for
    # every boolean column added from now on.
    is_leader = models.BooleanField(default=False, db_default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["team", "person"], name="unique_team_member"),
        ]

    def __str__(self) -> str:
        return f"{self.person} in {self.team}"
