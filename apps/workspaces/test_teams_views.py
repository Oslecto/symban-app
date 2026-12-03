"""K398.3: the Teams page by role (a workspace Owner, a team leader, a
plain member of the team), with the edges of request 464: only Owners
create, rename and delete; Owners and leaders change people and leaders; a
team with boards stays; a board of the team the person does not open is
never named."""

import re

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory
from apps.workspaces._teams_helpers import Crew, crew
from apps.workspaces.gateways import team_gateway


def _as(person_id: int) -> Client:
    client = Client()
    client.force_login(User.objects.get(pk=person_id))
    return client


def _url(name: str, c: Crew, **kwargs: int) -> str:
    return reverse(f"workspaces:{name}", kwargs={"team_id": c.team_id, **kwargs})


def _team_names(c: Crew) -> list[str]:
    return [team.name for team in team_gateway.list_teams(c.workspace_id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestTeamsPage:
    def test_every_person_reads_the_teams(self) -> None:
        c = crew()
        client = _as(c.outsider)

        listing = client.get(reverse("workspaces:teams")).content.decode()
        page = client.get(_url("team", c)).content.decode()

        assert "Growth" in listing
        assert "Only a workspace Owner creates teams." in listing
        assert "View only" in page
        assert 'name="person_id"' not in page

    def test_the_owner_gets_every_control(self) -> None:
        c = crew()

        html = _as(c.owner).get(_url("team", c)).content.decode()

        for control in ("Rename", "Delete team", "Add a person", 'aria-pressed="true"'):
            assert control in html

    def test_a_leader_manages_people_but_not_the_team(self) -> None:
        c = crew()

        html = _as(c.leader).get(_url("team", c)).content.decode()

        assert "You can manage" in html
        assert 'name="person_id"' in html
        assert "Create team" not in html
        assert _url("delete_team", c) not in html

    def test_a_team_of_another_workspace_is_not_found(self) -> None:
        c, other = crew(), crew()

        assert _as(c.owner).get(_url("team", other)).status_code == 404

    def test_a_private_board_of_the_team_is_named_to_its_leader_only(self) -> None:
        c = crew()
        BoardFactory.create(
            workspace_id=c.workspace_id,
            name="Leader notes",
            visibility=BoardVisibility.PRIVATE,
            team_id=c.team_id,
        )

        assert "Leader notes" not in _as(c.member).get(_url("team", c)).content.decode()
        assert "Leader notes" in _as(c.leader).get(_url("team", c)).content.decode()

    def test_the_list_leads_to_a_page_per_team_and_edits_nothing(self) -> None:
        # K421 (K409.7): Teams is a list; each row is a link to the team's page.
        c = crew()

        html = _as(c.owner).get(reverse("workspaces:teams")).content.decode()

        rows = html[html.index('aria-label="Teams"') :]
        assert re.search(rf'<a href="{_url("team", c)}"[^>]*>.*?Growth', rows, re.S)
        assert re.search(r"2 people · 0 boards · Leader: \S", rows)
        assert 'name="person_id"' not in html
        assert _url("rename_team", c) not in html

    def test_a_team_page_shows_its_people_leaders_and_boards_not_the_list(self) -> None:
        c = crew()
        BoardFactory.create(
            workspace_id=c.workspace_id,
            name="Landings",
            visibility=BoardVisibility.TEAM,
            team_id=c.team_id,
        )
        User.objects.filter(pk=c.leader).update(first_name="Lena")

        html = _as(c.member).get(_url("team", c)).content.decode()

        assert re.search(r"<h1[^>]*>Growth</h1>", html)
        assert "2 people · 1 board" in html
        people = html[html.index('aria-label="People of Growth"') :]
        assert re.search(r"Lena.*?Leader", people, re.S)
        assert 'aria-label="Boards of Growth"' in html and ">Landings</a>" in html
        assert 'aria-label="Teams"' not in html

    def test_the_owner_creates_a_team_in_a_dialog(self) -> None:
        c = crew()

        html = _as(c.owner).get(reverse("workspaces:teams")).content.decode()

        assert 'command="show-modal" commandfor="new-team-dialog"' in html
        dialog = html[html.index('<dialog id="new-team-dialog"') :]
        dialog = dialog[: dialog.index("</dialog>")]
        assert f'action="{reverse("workspaces:create_team")}"' in dialog
        assert 'name="name"' in dialog and "Create team" in dialog

    @pytest.mark.parametrize("who", ["leader", "member"])
    def test_no_one_else_gets_the_dialog(self, who: str) -> None:
        c = crew()

        html = _as(getattr(c, who)).get(reverse("workspaces:teams")).content.decode()

        assert "new-team-dialog" not in html

    def test_a_long_name_wraps_instead_of_scrolling_sideways(self) -> None:
        # K419 review: an unbroken name overflowed at 360px.
        c = crew()

        html = _as(c.owner).get(_url("team", c)).content.decode()

        assert re.search(r'<h1 class="[^"]*\[overflow-wrap:anywhere\][^"]*">Growth</h1>', html)

    def test_the_avatar_menu_links_it_after_members(self) -> None:
        # K398.5, request 464 default 9; K403 orders Members · Teams · Reports.
        c = crew()

        html = _as(c.member).get(reverse("workspaces:teams")).content.decode()

        menu = html[html.index('id="account-menu"') :]
        members, teams = reverse("workspaces:members"), reverse("workspaces:teams")
        assert menu.index(f'href="{members}"') < menu.index(f'href="{teams}"')
        assert f'href="{teams}" aria-current="page"' in menu
        assert f'href="{members}" aria-current="page"' not in menu

    def test_the_members_page_shows_each_persons_teams(self) -> None:
        c = crew()

        html = _as(c.outsider).get(reverse("workspaces:members")).content.decode()

        assert "Growth · Leader" in html
        assert "No team" in html


@pytest.mark.integration
@pytest.mark.django_db
class TestOwnerActions:
    def test_the_owner_creates_a_team_and_lands_on_it(self) -> None:
        c = crew()

        response = _as(c.owner).post(reverse("workspaces:create_team"), {"name": "Sales"})

        [sales] = [t for t in team_gateway.list_teams(c.workspace_id) if t.name == "Sales"]
        assert response.status_code == 302
        assert response["Location"] == reverse("workspaces:team", kwargs={"team_id": sales.pk})

    def test_a_taken_name_says_so(self) -> None:
        c = crew()

        response = _as(c.owner).post(
            reverse("workspaces:create_team"), {"name": "growth"}, follow=True
        )

        assert "There is already a team with this name." in response.content.decode()
        assert _team_names(c) == ["Growth"]

    @pytest.mark.parametrize("who", ["leader", "member"])
    def test_anyone_else_is_forbidden(self, who: str) -> None:
        c = crew()
        client = _as(getattr(c, who))

        responses = [
            client.post(reverse("workspaces:create_team"), {"name": "Sales"}),
            client.post(_url("rename_team", c), {"name": "Sales"}),
            client.post(_url("delete_team", c)),
        ]

        assert [r.status_code for r in responses] == [403, 403, 403]
        assert _team_names(c) == ["Growth"]

    def test_the_owner_renames_a_team(self) -> None:
        c = crew()

        _as(c.owner).post(_url("rename_team", c), {"name": "Sales"})

        assert c.team() == ("Sales", 1)

    def test_a_team_with_boards_stays_and_the_page_names_them(self) -> None:
        c = crew()
        BoardFactory.create(
            workspace_id=c.workspace_id,
            name="Landings",
            visibility=BoardVisibility.TEAM,
            team_id=c.team_id,
        )

        response = _as(c.owner).post(_url("delete_team", c), follow=True)

        assert "This team still has boards: Landings." in response.content.decode()
        assert c.team() == ("Growth", 0)

    def test_the_owner_deletes_an_empty_team(self) -> None:
        c = crew()

        response = _as(c.owner).post(_url("delete_team", c))

        assert response["Location"] == reverse("workspaces:teams")
        assert c.team() is None


@pytest.mark.integration
@pytest.mark.django_db
class TestPeopleActions:
    def test_a_leader_adds_marks_and_removes_a_person(self) -> None:
        c = crew()
        client = _as(c.leader)

        client.post(_url("add_team_member", c), {"person_id": c.outsider})
        client.post(_url("set_team_leader", c, person_id=c.outsider), {"leader": "1"})
        added = c.people()
        client.post(_url("remove_team_member", c, person_id=c.outsider))

        assert (c.outsider, True) in added
        assert c.people() == sorted([(c.leader, True), (c.member, False)])

    def test_a_plain_member_is_forbidden(self) -> None:
        c = crew()
        client = _as(c.member)

        responses = [
            client.post(_url("add_team_member", c), {"person_id": c.outsider}),
            client.post(_url("set_team_leader", c, person_id=c.member), {"leader": "1"}),
            client.post(_url("remove_team_member", c, person_id=c.leader)),
        ]

        assert [r.status_code for r in responses] == [403, 403, 403]
        assert c.people() == sorted([(c.leader, True), (c.member, False)])

    def test_someone_outside_the_workspace_is_refused(self) -> None:
        c, other = crew(), crew()

        response = _as(c.owner).post(
            _url("add_team_member", c), {"person_id": other.member}, follow=True
        )

        assert "This person is not a member of the workspace." in response.content.decode()
        assert len(c.people()) == 2

    def test_a_bad_leader_choice_changes_nothing(self) -> None:
        c = crew()

        response = _as(c.owner).post(
            _url("set_team_leader", c, person_id=c.member), {"leader": "yes"}, follow=True
        )

        assert "Choose leader or not." in response.content.decode()
        assert (c.member, False) in c.people()
