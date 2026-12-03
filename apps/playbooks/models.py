from django.conf import settings
from django.db import models

from apps.agents.models import Agent
from apps.boards.models import Board
from apps.workspaces.models import Workspace

# Who can write a version: people in the UI, agents through MCP.
ACTOR_KINDS = ("person", "agent")
# K438: which of a board's texts a version belongs to (domain Document).
DOCUMENTS = ("playbook", "keep_running")


class PlaybookRevision(models.Model):
    """One version of a board's playbook (`agent` null, K57) or of one of its
    agents' role (K44). The newest version is the current text and the rows
    are its history: never updated, never deleted one by one.

    A save inserts the version after the one it read. The unique version
    per subject is the compare and set: a second save on the same base
    fails instead of silently replacing the first. Two partial constraints
    instead of one with `nulls_distinct=False`, which needs Postgres 15.

    `actor_kind` says who wrote it even after the person or agent is
    deleted (SET_NULL keeps the history), as in the task timeline.
    """

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="+")
    # K57: the board whose playbook this is; for a role, its agent's board.
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="+")
    agent = models.ForeignKey(
        Agent, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    # K438: "keep_running" is the board's own "Keep it running" instruction;
    # a role is always a "playbook" document of its agent.
    document = models.CharField(
        max_length=20,
        choices=[(d, d) for d in DOCUMENTS],
        default="playbook",
        db_default="playbook",
    )
    # K438.2: set on one person's own "Keep it running" instruction for the
    # board, which only that person reads and edits; deleted with them.
    person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    version = models.PositiveIntegerField()
    content = models.TextField(blank=True, default="")
    reverted_from_version = models.PositiveIntegerField(null=True, blank=True)
    actor_kind = models.CharField(max_length=10, choices=[(k, k) for k in ACTOR_KINDS])
    actor_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    actor_agent = models.ForeignKey(
        Agent, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["workspace", "agent", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["board", "document", "version"],
                condition=models.Q(agent__isnull=True, person__isnull=True),
                name="unique_board_document_version_v2",
            ),
            models.UniqueConstraint(
                fields=["board", "person", "version"],
                condition=models.Q(person__isnull=False),
                name="unique_person_instruction_version",
            ),
            models.UniqueConstraint(
                fields=["agent", "version"],
                condition=models.Q(agent__isnull=False),
                name="unique_role_version",
            ),
            models.CheckConstraint(
                condition=models.Q(version__gte=1), name="playbook_version_starts_at_1"
            ),
            models.CheckConstraint(
                condition=models.Q(document="playbook") | models.Q(agent__isnull=True),
                name="keep_running_has_no_agent",
            ),
            models.CheckConstraint(
                condition=models.Q(person__isnull=True) | models.Q(document="keep_running"),
                name="only_keep_running_has_a_person",
            ),
            models.CheckConstraint(
                condition=models.Q(reverted_from_version__isnull=True)
                | models.Q(reverted_from_version__lt=models.F("version")),
                name="playbook_reverts_to_an_older_version",
            ),
            models.CheckConstraint(
                condition=models.Q(actor_kind="person", actor_agent__isnull=True)
                | models.Q(actor_kind="agent", actor_person__isnull=True),
                name="playbook_actor_matches_kind",
            ),
        ]

    def __str__(self) -> str:
        subject = "playbook" if self.agent_id is None else f"role of agent {self.agent_id}"
        return f"{subject} v{self.version}"
