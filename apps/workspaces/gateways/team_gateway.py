"""The teams of a workspace and their people (K398): the Team and
TeamMember tables. Who may change what is the use cases' (domain/teams.py);
what a team opens is apps/boards/gateways/board_access_gateway's."""

from django.db import IntegrityError, transaction
from django.db.models import Count, F, ProtectedError

from apps.workspaces.domain.exceptions import TeamHasBoards, TeamNameTaken, TeamNotFound
from apps.workspaces.models import Team, TeamMember


def create(workspace_id: int, name: str) -> Team:
    """A new team; TeamNameTaken when the workspace has one of that name,
    whatever the case."""
    try:
        with transaction.atomic():
            return Team.objects.create(workspace_id=workspace_id, name=name)
    except IntegrityError as exc:
        raise TeamNameTaken() from exc


def lock(workspace_id: int, team_id: int) -> Team:
    """One team of the workspace, row-locked until the transaction ends.
    Raises TeamNotFound, also for a team of another workspace."""
    team = Team.objects.select_for_update().filter(pk=team_id, workspace_id=workspace_id).first()
    if team is None:
        raise TeamNotFound()
    return team


def find(workspace_id: int, team_id: int) -> Team | None:
    """One team of the workspace with its people, or None (also for a team
    of another workspace)."""
    return (
        Team.objects.filter(pk=team_id, workspace_id=workspace_id)
        .prefetch_related("members")
        .first()
    )


def rename(team_id: int, name: str) -> int:
    """Store the name and return the team's new revision; TeamNameTaken
    when another team of the workspace has it."""
    try:
        with transaction.atomic():
            Team.objects.filter(pk=team_id).update(name=name, revision=F("revision") + 1)
    except IntegrityError as exc:
        raise TeamNameTaken() from exc
    return Team.objects.values_list("revision", flat=True).get(pk=team_id)


def bump_revision(team_id: int) -> int:
    """Count one more published change of the team and return it."""
    Team.objects.filter(pk=team_id).update(revision=F("revision") + 1)
    return Team.objects.values_list("revision", flat=True).get(pk=team_id)


def delete(team_id: int) -> None:
    """Delete the team and its people rows. TeamHasBoards while a board
    still names it (Board.team is PROTECT)."""
    try:
        with transaction.atomic():
            Team.objects.filter(pk=team_id).delete()
    except ProtectedError as exc:
        raise TeamHasBoards(tuple(board_names(team_id))) from exc


def board_names(team_id: int) -> list[str]:
    """Names of every board of the team, archived ones too."""
    return list(Team.objects.get(pk=team_id).boards.order_by("name").values_list("name", flat=True))


def boards(team_id: int, board_ids: set[int]) -> list[tuple[int, str, str]]:
    """(id, name, visibility) of the team's active boards among `board_ids`
    (the ones the viewer opens), by name."""
    rows = Team.objects.get(pk=team_id).boards.filter(pk__in=board_ids, archived_at__isnull=True)
    return list(rows.order_by("name").values_list("id", "name", "visibility"))


def list_teams(workspace_id: int) -> list[Team]:
    """The workspace's teams by name, with their people and users."""
    return list(
        Team.objects.filter(workspace_id=workspace_id)
        .prefetch_related("members__person")
        .order_by("name")
    )


def board_counts(workspace_id: int, board_ids: set[int]) -> dict[int, int]:
    """How many active boards among `board_ids` each team of the workspace
    has; a team with none is left out."""
    rows = (
        Team.objects.filter(
            workspace_id=workspace_id, boards__pk__in=board_ids, boards__archived_at__isnull=True
        )
        .annotate(count=Count("boards"))
        .values_list("pk", "count")
    )
    return dict(rows)


def is_leader(team_id: int, person_id: int) -> bool:
    return TeamMember.objects.filter(team_id=team_id, person_id=person_id, is_leader=True).exists()


def is_in(team_id: int, person_id: int) -> bool:
    return TeamMember.objects.filter(team_id=team_id, person_id=person_id).exists()


def add_member(team_id: int, person_id: int) -> bool:
    """Put a person in a team; False when they already were (the unique
    constraint keeps one row), so a replayed call changes nothing."""
    _, created = TeamMember.objects.get_or_create(team_id=team_id, person_id=person_id)
    return created


def remove_member(team_id: int, person_id: int) -> bool:
    """Take a person out of a team; False when they were not in it."""
    deleted, _ = TeamMember.objects.filter(team_id=team_id, person_id=person_id).delete()
    return deleted > 0


def set_leader(team_id: int, person_id: int, is_leader: bool) -> bool:
    """Mark or unmark a person of the team as a leader (compare and set):
    False when they already were as asked, or are not in the team."""
    changed = (
        TeamMember.objects.filter(team_id=team_id, person_id=person_id)
        .exclude(is_leader=is_leader)
        .update(is_leader=is_leader)
    )
    return changed == 1


def remove_from_all(workspace_id: int, person_id: int) -> int:
    """Take a person out of every team of the workspace (they left it,
    request 464 default 6); how many rows went."""
    rows = TeamMember.objects.filter(team__workspace_id=workspace_id, person_id=person_id)
    deleted, _ = rows.delete()
    return deleted
