import pytest

from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory
from apps.workspaces.domain.exceptions import TeamHasBoards, TeamNameTaken, TeamNotFound
from apps.workspaces.factories import TeamFactory, TeamMemberFactory, UserFactory, WorkspaceFactory
from apps.workspaces.gateways import team_gateway
from apps.workspaces.models import Team, TeamMember


def _rows(team: Team) -> list[tuple[int, bool]]:
    return list(team.members.order_by("person_id").values_list("person_id", "is_leader"))


@pytest.mark.integration
@pytest.mark.django_db
class TestTeams:
    def test_creates_a_team(self) -> None:
        workspace = WorkspaceFactory.create()

        team = team_gateway.create(workspace.id, "Growth")

        assert list(Team.objects.values_list("workspace_id", "name", "revision")) == [
            (workspace.id, "Growth", 0)
        ]
        assert team.pk == Team.objects.get().pk

    def test_a_name_is_taken_whatever_the_case(self) -> None:
        team = TeamFactory.create(name="Growth")

        with pytest.raises(TeamNameTaken):
            team_gateway.create(team.workspace_id, "growth")
        assert Team.objects.count() == 1

    def test_another_workspace_may_use_the_name(self) -> None:
        TeamFactory.create(name="Growth")

        team_gateway.create(WorkspaceFactory.create().id, "Growth")

        assert Team.objects.filter(name="Growth").count() == 2

    def test_renames_and_counts_the_change(self) -> None:
        team = TeamFactory.create(name="Growth")

        revision = team_gateway.rename(team.pk, "Sales")

        team.refresh_from_db()
        assert (team.name, team.revision, revision) == ("Sales", 1, 1)

    def test_a_rename_to_a_taken_name_changes_nothing(self) -> None:
        team = TeamFactory.create(name="Growth")
        TeamFactory.create(workspace=team.workspace, name="Sales")

        with pytest.raises(TeamNameTaken):
            team_gateway.rename(team.pk, "SALES")
        team.refresh_from_db()
        assert (team.name, team.revision) == ("Growth", 0)

    def test_locks_a_team_of_the_workspace_only(self) -> None:
        team = TeamFactory.create()

        assert team_gateway.lock(team.workspace_id, team.pk) == team
        with pytest.raises(TeamNotFound):
            team_gateway.lock(WorkspaceFactory.create().id, team.pk)

    def test_finds_a_team_of_the_workspace_only(self) -> None:
        team = TeamFactory.create()

        assert team_gateway.find(team.workspace_id, team.pk) == team
        assert team_gateway.find(WorkspaceFactory.create().id, team.pk) is None

    def test_bumps_the_revision(self) -> None:
        team = TeamFactory.create()

        assert (team_gateway.bump_revision(team.pk), team_gateway.bump_revision(team.pk)) == (1, 2)

    def test_deletes_a_team_and_its_people(self) -> None:
        member = TeamMemberFactory.create()

        team_gateway.delete(member.team_id)

        assert (Team.objects.count(), TeamMember.objects.count()) == (0, 0)

    def test_a_team_with_boards_stays_and_names_them(self) -> None:
        team = TeamFactory.create()
        for name in ("Notes", "Landings"):
            BoardFactory.create(
                workspace=team.workspace, name=name, visibility=BoardVisibility.TEAM, team=team
            )

        with pytest.raises(TeamHasBoards) as error:
            team_gateway.delete(team.pk)

        assert error.value.board_names == ("Landings", "Notes")
        assert Team.objects.filter(pk=team.pk).exists()

    def test_lists_the_workspace_teams_by_name(self) -> None:
        workspace = WorkspaceFactory.create()
        sales = TeamFactory.create(workspace=workspace, name="Sales")
        growth = TeamFactory.create(workspace=workspace, name="Growth")
        TeamFactory.create()

        assert team_gateway.list_teams(workspace.id) == [growth, sales]


@pytest.mark.integration
@pytest.mark.django_db
class TestTeamBoards:
    def test_counts_and_lists_only_the_given_active_boards(self) -> None:
        team = TeamFactory.create()
        seen = BoardFactory.create(
            workspace=team.workspace, name="Seen", visibility=BoardVisibility.TEAM, team=team
        )
        hidden = BoardFactory.create(
            workspace=team.workspace, visibility=BoardVisibility.PRIVATE, team=team
        )
        archived = BoardFactory.create(
            workspace=team.workspace, visibility=BoardVisibility.TEAM, team=team
        )
        archived.archived_at = archived.created_at
        archived.save()
        TeamFactory.create(workspace=team.workspace)
        opened = {seen.pk, archived.pk}

        assert team_gateway.boards(team.pk, opened) == [(seen.pk, "Seen", "team")]
        assert team_gateway.board_counts(team.workspace_id, opened) == {team.pk: 1}
        assert hidden.pk not in opened


@pytest.mark.integration
@pytest.mark.django_db
class TestPeople:
    def test_idempotent_adding_twice_keeps_one_row(self) -> None:
        team, person = TeamFactory.create(), UserFactory.create()

        first = team_gateway.add_member(team.pk, person.pk)
        second = team_gateway.add_member(team.pk, person.pk)

        assert (first, second) == (True, False)
        assert _rows(team) == [(person.pk, False)]

    def test_idempotent_removing_twice(self) -> None:
        member = TeamMemberFactory.create()

        first = team_gateway.remove_member(member.team_id, member.person_id)
        second = team_gateway.remove_member(member.team_id, member.person_id)

        assert (first, second) == (True, False)
        assert not TeamMember.objects.exists()

    def test_idempotent_marking_a_leader_twice(self) -> None:
        member = TeamMemberFactory.create()

        first = team_gateway.set_leader(member.team_id, member.person_id, True)
        second = team_gateway.set_leader(member.team_id, member.person_id, True)

        assert (first, second) == (True, False)
        assert _rows(member.team) == [(member.person_id, True)]
        assert team_gateway.is_leader(member.team_id, member.person_id) is True

    def test_a_leader_mark_needs_the_person_in_the_team(self) -> None:
        team, person = TeamFactory.create(), UserFactory.create()

        assert team_gateway.set_leader(team.pk, person.pk, True) is False
        assert not TeamMember.objects.exists()
        assert team_gateway.is_in(team.pk, person.pk) is False

    def test_removes_a_person_from_every_team_of_one_workspace(self) -> None:
        workspace = WorkspaceFactory.create()
        person = UserFactory.create()
        for team in (TeamFactory.create(workspace=workspace) for _ in range(2)):
            TeamMemberFactory.create(team=team, person=person, is_leader=True)
        elsewhere = TeamMemberFactory.create(person=person)

        assert team_gateway.remove_from_all(workspace.id, person.pk) == 2
        assert list(TeamMember.objects.all()) == [elsewhere]
