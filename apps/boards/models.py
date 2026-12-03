from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.boards.domain.access import BoardVisibility
from apps.workspaces.models import Team, Workspace


class Board(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="boards")
    name = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)
    # Counts the changes published to a workspace webhook (K31.5.2): with
    # the event and the id it makes their stable event_id. Bumped by the
    # use case that changes the row, in its transaction; never decreases.
    revision = models.PositiveIntegerField(default=0)
    # K68: every task of the board gets the key "<key_prefix><n>" from this
    # counter, taken with an UPDATE that row-locks the board until the
    # creating transaction ends. Set once, when the board is created.
    key_prefix = models.CharField(max_length=5)
    next_task_number = models.PositiveIntegerField(default=1)
    # K157: an archived board keeps all its data but fires nothing (no
    # dispatch, no integration). Null = active. Who archived it is a person
    # or an agent, kept while archived only; SET_NULL keeps the board when
    # that person or agent is deleted.
    archived_at = models.DateTimeField(null=True, blank=True)
    archived_by_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # A string reference: apps.agents.models imports this module.
    archived_by_agent = models.ForeignKey(
        "agents.Agent", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # K284: the secret of the board's public version URL. Null until someone
    # asks for the URL (board_gateway.ensure_watch_key).
    watch_key = models.CharField(max_length=64, null=True, blank=True)
    # K395: who opens the board (apps/boards/domain/access.py). db_default
    # (K281): every board that exists, and every board the previous release
    # creates during the deploy, stays open to the workspace as before.
    # K395.6: who created the board, the person who manages its access
    # with the workspace Owners. Null for the boards made before it, for one
    # an agent made, or once that person is deleted: only Owners manage it.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    visibility = models.CharField(
        max_length=10,
        choices=[(v.value, v.value) for v in BoardVisibility],
        default=BoardVisibility.WORKSPACE.value,
        db_default=BoardVisibility.WORKSPACE.value,
    )
    # K398: the board's team. A Team board has one, whose people open it; a
    # private board may have one, whose leaders open it; a workspace board
    # has none (board_team_matches_visibility). Always a team of the
    # board's workspace: the composite foreign key board_team_in_its_workspace
    # (boards 0016, raw SQL as agents 0012). PROTECT: a team with boards is
    # not deleted (request 464, default 7). Null for every board before it.
    team = models.ForeignKey(
        Team, on_delete=models.PROTECT, null=True, blank=True, related_name="boards"
    )

    class Meta:
        ordering = ["name"]
        # Two workspaces may each have a "Backlog"; one workspace may not, nor
        # a "Backlog" and a "backlog".
        constraints = [
            models.UniqueConstraint(
                "workspace", Lower("name"), name="unique_board_name_ci_per_workspace"
            ),
            # What the agent's composite foreign key points at (K57.3): an
            # agent's board is a board of the agent's workspace.
            models.UniqueConstraint(fields=["id", "workspace"], name="unique_board_id_workspace"),
            models.CheckConstraint(
                condition=models.Q(key_prefix__regex=r"^[A-Z]{1,5}$"),
                name="board_key_prefix_is_1_to_5_letters",
            ),
            models.CheckConstraint(
                condition=models.Q(archived_by_person__isnull=True)
                | models.Q(archived_by_agent__isnull=True),
                name="board_archived_by_one_actor",
            ),
            models.CheckConstraint(
                condition=models.Q(archived_at__isnull=False)
                | models.Q(archived_by_person__isnull=True, archived_by_agent__isnull=True),
                name="board_archiver_only_while_archived",
            ),
            models.CheckConstraint(
                condition=models.Q(visibility__in=[v.value for v in BoardVisibility]),
                name="board_visibility_is_known",
            ),
            models.CheckConstraint(
                condition=models.Q(visibility=BoardVisibility.WORKSPACE.value, team__isnull=True)
                | models.Q(visibility=BoardVisibility.TEAM.value, team__isnull=False)
                | models.Q(visibility=BoardVisibility.PRIVATE.value),
                name="board_team_matches_visibility",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class BoardMember(models.Model):
    """A person added to a board by name (K395). It is what opens a private
    board to someone who is not a workspace owner; on a workspace board it
    changes nothing yet. Who created a board is one of its members."""

    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="members")
    person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="board_memberships"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["board", "person"], name="unique_board_member"),
        ]

    def __str__(self) -> str:
        return f"{self.person} on {self.board}"


class Column(models.Model):
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="columns")
    name = models.CharField(max_length=80)
    # 0-based, contiguous within a board. Deferred so a future reorder can
    # swap two positions inside one transaction.
    position = models.PositiveIntegerField()
    # A task entering this column wakes its assigned agents (#27).
    is_trigger = models.BooleanField(default=False)
    # Counts the changes published to a workspace webhook (K31.5.2): with
    # the event and the id it makes their stable event_id. Bumped by the
    # use case that changes the row, in its transaction; never decreases.
    revision = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["board", "position"]
        constraints = [
            models.UniqueConstraint(
                fields=["board", "position"],
                name="unique_column_position_per_board",
                deferrable=models.Deferrable.DEFERRED,
            ),
            # What the task's composite foreign key points at (K68): a
            # task's board is its column's board.
            models.UniqueConstraint(fields=["id", "board"], name="unique_column_id_board"),
        ]

    def __str__(self) -> str:
        return self.name


class BoardField(models.Model):
    """A field every card of a board can fill in (K257). The checks live
    in apps/boards/domain/card_fields.py; the constraints below keep the
    rows that the domain would never write out of the table.

    Removing a field archives it (archived_at), so its values stay. A key
    belongs to one field of the board for good, archived or not, so a
    field brought back finds its values again."""

    class Type(models.TextChoices):
        TEXT = "text"
        LONG_TEXT = "long_text"
        URL = "url"
        DATE = "date"
        NUMBER = "number"
        SELECT = "select"

    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="card_fields")
    key = models.CharField(max_length=40)
    name = models.CharField(max_length=40)
    type = models.CharField(max_length=10, choices=Type.choices)
    # The choices of a select field, in order; empty for the other types.
    options = models.JSONField(default=list, blank=True)
    # 0-based order among the board's active fields. Archived fields keep
    # their last one, which nothing reads.
    position = models.PositiveIntegerField()
    on_card = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["board", "position"]
        constraints = [
            models.UniqueConstraint(fields=["board", "key"], name="unique_board_field_key"),
            models.CheckConstraint(
                condition=models.Q(
                    type__in=["text", "long_text", "url", "date", "number", "select"]
                ),
                name="board_field_type_is_known",
            ),
            models.CheckConstraint(
                condition=~models.Q(type="long_text", on_card=True),
                name="board_field_long_text_not_on_card",
            ),
        ]

    def __str__(self) -> str:
        return self.name
