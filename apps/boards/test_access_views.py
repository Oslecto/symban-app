"""K395.6: making a board private and sharing it, on the New board form and
the board's Access page, by role (the creator, an Owner, a Member who did
not create it), with the edge cases of the approved solution."""

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from apps.boards._access_helpers import Squad, Team, squad, team
from apps.boards.domain.access import BoardVisibility
from apps.boards.gateways import board_access_gateway
from apps.boards.models import Board
from apps.workspaces.factories import TeamMemberFactory

HTMX = {"HX-Request": "true"}
PRIVATE, WORKSPACE = BoardVisibility.PRIVATE, BoardVisibility.WORKSPACE


def _as(person_id: int) -> Client:
    client = Client()
    client.force_login(User.objects.get(pk=person_id))
    return client


def _access(t: Team) -> str:
    return reverse("boards:access", kwargs={"board_id": t.board_id})


def _visibility(t: Team) -> str:
    return reverse("boards:access_visibility", kwargs={"board_id": t.board_id})


def _board_page(t: Team) -> str:
    return reverse("boards:board", kwargs={"board_id": t.board_id})


def _stored(t: Team) -> str:
    return Board.objects.get(pk=t.board_id).visibility


@pytest.mark.integration
@pytest.mark.django_db
class TestNewBoard:
    def test_creates_a_private_board_with_the_creator_as_its_member(self) -> None:
        t = team()

        response = _as(t.member).post(
            reverse("boards:new"), {"name": "Mine", "template": "blank", "visibility": "private"}
        )

        board = Board.objects.get(workspace_id=t.workspace_id, name="Mine")
        assert response.status_code == 302
        assert (board.visibility, board.created_by_id) == (PRIVATE, t.member)
        assert board_access_gateway.member_ids(board.pk) == [t.member]

    def test_the_form_offers_workspace_checked(self) -> None:
        t = team()

        html = _as(t.member).get(reverse("boards:new")).content.decode()

        assert 'name="visibility" value="workspace" checked' in html
        assert 'name="visibility" value="private"' in html

    def test_anything_but_private_or_team_is_the_workspace(self) -> None:
        t = team()

        _as(t.member).post(
            reverse("boards:new"), {"name": "Mine", "template": "blank", "visibility": "everyone"}
        )

        assert Board.objects.get(name="Mine").visibility == WORKSPACE


@pytest.mark.integration
@pytest.mark.django_db
class TestAccessPage:
    @pytest.mark.parametrize("who", ["creator", "owner"])
    def test_the_creator_and_an_owner_manage_it(self, who: str) -> None:
        t = team(PRIVATE)

        html = _as(getattr(t, who)).get(_access(t)).content.decode()

        assert "View only." not in html
        assert "Add a person" in html

    def test_a_member_who_did_not_create_it_only_reads_it(self) -> None:
        t = team()

        html = _as(t.member).get(_access(t)).content.decode()

        assert "View only." in html
        assert 'value="private" disabled' in html

    def test_lists_members_and_the_owners_who_open_it_anyway(self) -> None:
        t = team(PRIVATE)

        html = _as(t.creator).get(_access(t)).content.decode()

        assert "People added to this board" in html
        assert "Workspace Owner: sees every board" in html

    def test_says_what_public_links_still_do(self) -> None:
        # K395.6 review: the watch URL answers only whether something changed
        # and a public form only takes cards; neither shows the board.
        t = team(PRIVATE)

        html = _as(t.creator).get(_access(t)).content.decode()

        assert "still sees it" not in html
        assert "A public form still accepts cards from anyone with its link" in html
        assert "says only that something changed, not what" in html

    def test_a_member_off_a_private_board_gets_not_found(self) -> None:
        t = team(PRIVATE)

        assert _as(t.member).get(_access(t)).status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestChangeVisibility:
    def test_going_private_asks_first_who_would_lose_access(self) -> None:
        t = team()

        response = _as(t.creator).post(_visibility(t), {"visibility": "private"})

        assert response.status_code == 200
        assert "1 person will lose access" in response.content.decode()
        assert _stored(t) == WORKSPACE

    def test_while_asking_private_is_the_checked_choice(self) -> None:
        # K395.6 review: the confirmation is about going private, so the
        # choices under it show Private, not the stored Workspace.
        t = team()

        html = _as(t.creator).post(_visibility(t), {"visibility": "private"}).content.decode()

        assert 'name="visibility" value="private" checked' in html
        assert 'value="workspace" checked' not in html

    def test_confirmed_it_becomes_private(self) -> None:
        t = team()

        response = _as(t.creator).post(_visibility(t), {"visibility": "private", "confirm": "1"})

        assert (response.status_code, response["Location"]) == (302, _access(t))
        assert _stored(t) == PRIVATE

    def test_a_member_who_did_not_create_it_is_forbidden(self) -> None:
        t = team()

        response = _as(t.member).post(_visibility(t), {"visibility": "private", "confirm": "1"})

        assert response.status_code == 403
        assert "creator, its team&#x27;s leaders or a workspace Owner" in response.content.decode()
        assert _stored(t) == WORKSPACE

    def test_back_to_workspace_and_private_again_keeps_the_people(self) -> None:
        t = team(PRIVATE)
        board_access_gateway.add_member(t.board_id, t.member)
        client = _as(t.creator)

        client.post(_visibility(t), {"visibility": "workspace"})
        client.post(_visibility(t), {"visibility": "private", "confirm": "1"})

        assert _stored(t) == PRIVATE
        assert board_access_gateway.member_ids(t.board_id) == sorted([t.creator, t.member])
        assert _as(t.member).get(_board_page(t), follow=True).status_code == 200

    def test_a_bad_choice_is_400(self) -> None:
        t = team()

        response = _as(t.creator).post(_visibility(t), {"visibility": "everyone"})

        assert response.status_code == 400


@pytest.mark.integration
@pytest.mark.django_db
class TestMembers:
    def test_sharing_opens_the_private_board_to_that_person(self) -> None:
        t = team(PRIVATE)
        add = reverse("boards:access_add", kwargs={"board_id": t.board_id})
        assert _as(t.member).get(_board_page(t)).status_code == 404

        _as(t.creator).post(add, {"person_id": t.member})

        assert _as(t.member).get(_board_page(t), follow=True).status_code == 200

    def test_a_person_removed_while_viewing_gets_not_found_next(self) -> None:
        t = team(PRIVATE)
        board_access_gateway.add_member(t.board_id, t.member)
        viewer = _as(t.member)
        assert viewer.get(_board_page(t), follow=True).status_code == 200
        remove = reverse(
            "boards:access_remove", kwargs={"board_id": t.board_id, "person_id": t.member}
        )

        _as(t.owner).post(remove)

        live = reverse("boards:live", kwargs={"board_id": t.board_id})
        assert viewer.get(_board_page(t)).status_code == 404
        assert (viewer.get(live, headers=HTMX).status_code, b"") == (404, b"")

    def test_the_last_member_of_a_private_board_stays(self) -> None:
        t = team(PRIVATE)
        remove = reverse(
            "boards:access_remove", kwargs={"board_id": t.board_id, "person_id": t.creator}
        )

        response = _as(t.owner).post(remove)

        assert response.status_code == 422
        assert "keeps at least one member" in response.content.decode()
        assert board_access_gateway.member_ids(t.board_id) == [t.creator]

    def test_the_last_member_has_no_remove_button_and_says_why(self) -> None:
        # K395.6 review: removing them answers 422, so the page does not offer it.
        t = team(PRIVATE)
        remove = reverse(
            "boards:access_remove", kwargs={"board_id": t.board_id, "person_id": t.creator}
        )

        html = _as(t.owner).get(_access(t)).content.decode()

        assert f'action="{remove}"' not in html
        assert "A private board keeps at least one member." in html

    def test_with_two_members_each_can_be_removed(self) -> None:
        t = team(PRIVATE)
        board_access_gateway.add_member(t.board_id, t.member)

        html = _as(t.owner).get(_access(t)).content.decode()

        for person in (t.creator, t.member):
            remove = reverse(
                "boards:access_remove", kwargs={"board_id": t.board_id, "person_id": person}
            )
            assert f'action="{remove}"' in html
        assert "A private board keeps at least one member." not in html

    def test_a_member_who_did_not_create_it_may_not_add(self) -> None:
        t = team()
        add = reverse("boards:access_add", kwargs={"board_id": t.board_id})

        response = _as(t.member).post(add, {"person_id": t.owner})

        assert response.status_code == 403
        assert board_access_gateway.member_ids(t.board_id) == [t.creator]

    def test_no_person_is_400(self) -> None:
        t = team()
        add = reverse("boards:access_add", kwargs={"board_id": t.board_id})

        assert _as(t.creator).post(add, {}).status_code == 400


@pytest.mark.integration
@pytest.mark.django_db
class TestOwnerAccess:
    def test_an_owner_sees_the_board_under_owner_access_with_the_banner(self) -> None:
        t = team(PRIVATE)

        html = _as(t.owner).get(_board_page(t), follow=True).content.decode()

        assert "You see this board as a workspace Owner." in html
        assert "Owner access" in html
        assert board_access_gateway.member_ids(t.board_id) == [t.creator]

    def test_the_owner_note_is_a_button_in_the_context_strip(self) -> None:
        # K408: the short form stays in sight, the full sentence is its popover.
        t = team(PRIVATE)

        html = _as(t.owner).get(_board_page(t), follow=True).content.decode()

        strip = html.split('id="context-strip"', 1)[1].split("</main>", 1)[0]
        assert '<button type="button" popovertarget="access-note-owner"' in strip
        assert '<p id="access-note-owner" popover role="note"' in strip
        assert "You see this board as a workspace Owner." in strip.split("access-note-owner", 2)[2]

    def test_a_member_of_the_board_gets_no_banner(self) -> None:
        t = team(PRIVATE)

        html = _as(t.creator).get(_board_page(t), follow=True).content.decode()

        assert "You see this board as a workspace Owner." not in html
        assert "Owner access" not in html

    def test_the_header_shows_the_private_badge(self) -> None:
        t = team(PRIVATE)

        html = _as(t.creator).get(_board_page(t), follow=True).content.decode()

        assert 'aria-label="Access: private. Open access settings"' in html


TEAM = BoardVisibility.TEAM


def _team_board(visibility: BoardVisibility = TEAM) -> tuple[Team, Squad]:
    t = team()
    s = squad(t)
    _as(t.owner).post(
        _visibility(t), {"visibility": visibility.value, "team": s.team_id, "confirm": "1"}
    )
    return t, s


def _shape(t: Team) -> tuple[str, int | None]:
    board = Board.objects.get(pk=t.board_id)
    return board.visibility, board.team_id


@pytest.mark.integration
@pytest.mark.django_db
class TestTeams:
    """K398.4: the Team choice and the board's team on its Access page."""

    def test_no_team_choice_while_the_person_has_no_team(self) -> None:
        t = team()
        squad(t)

        html = _as(t.creator).get(_access(t)).content.decode()

        assert 'value="team"' not in html
        assert 'name="team"' not in html

    def test_the_owner_gets_the_team_choice_and_field(self) -> None:
        t = team()
        squad(t)

        html = _as(t.owner).get(_access(t)).content.decode()

        assert 'name="visibility" value="team"' in html
        assert '<option value="">No team</option>' in html
        assert "Growth" in html

    def test_a_team_board_opens_to_its_team_and_no_one_else(self) -> None:
        t, s = _team_board()

        status = {
            who: _as(person).get(_board_page(t), follow=True).status_code
            for who, person in (
                ("teammate", s.teammate),
                ("leader", s.leader),
                ("member", t.member),
            )
        }

        assert _shape(t) == (TEAM, s.team_id)
        assert status == {"teammate": 200, "leader": 200, "member": 404}

    def test_a_private_board_of_the_team_opens_to_its_leader_only(self) -> None:
        t, s = _team_board(PRIVATE)

        assert _as(s.leader).get(_board_page(t), follow=True).status_code == 200
        assert _as(s.teammate).get(_board_page(t), follow=True).status_code == 404

    def test_team_without_a_team_is_refused(self) -> None:
        t = team()
        squad(t)

        response = _as(t.owner).post(_visibility(t), {"visibility": "team", "team": ""})

        assert response.status_code == 422
        assert "Choose a team for a team board." in response.content.decode()
        assert _shape(t) == (WORKSPACE, None)

    def test_going_to_a_team_asks_first_and_names_who_loses_it(self) -> None:
        t = team()
        s = squad(t)

        response = _as(t.owner).post(_visibility(t), {"visibility": "team", "team": s.team_id})

        html = response.content.decode()
        assert "1 person will lose access" in html
        assert "Make it a team board" in html
        assert f'name="team" value="{s.team_id}"' in html
        assert _shape(t) == (WORKSPACE, None)

    def test_back_to_workspace_drops_the_team(self) -> None:
        # Review 21861: a private board with a team becoming a workspace one.
        t, s = _team_board(PRIVATE)

        _as(t.owner).post(_visibility(t), {"visibility": "workspace", "team": s.team_id})

        assert _shape(t) == (WORKSPACE, None)

    def test_its_leader_manages_the_board(self) -> None:
        t, s = _team_board()

        page = _as(s.leader).get(_access(t)).content.decode()
        response = _as(s.leader).post(
            _visibility(t), {"visibility": "private", "team": s.team_id, "confirm": "1"}
        )

        assert "View only" not in page
        assert response.status_code == 302
        assert _shape(t) == (PRIVATE, s.team_id)

    def test_a_plain_member_of_its_team_is_forbidden(self) -> None:
        t, s = _team_board()

        response = _as(s.teammate).post(_visibility(t), {"visibility": "workspace"})

        assert response.status_code == 403
        assert _shape(t) == (TEAM, s.team_id)

    def test_a_leader_of_another_team_gets_not_found(self) -> None:
        t, s = _team_board()
        dev = squad(t, "Dev")

        response = _as(dev.leader).post(_visibility(t), {"visibility": "workspace"})

        assert response.status_code == 404
        assert _shape(t) == (TEAM, s.team_id)

    def test_the_page_says_who_opens_it_through_the_team(self) -> None:
        t, _ = _team_board()

        html = _as(t.creator).get(_access(t)).content.decode()

        assert "Member of Growth (leader)" in html
        assert "Member of Growth</span>" in html

    def test_the_board_badge_names_its_team(self) -> None:
        t, _ = _team_board()

        html = _as(t.creator).get(_board_page(t), follow=True).content.decode()

        assert "Team · Growth" in html

    def test_the_last_member_of_a_team_board_may_go(self) -> None:
        # Its team still opens it: only a private board keeps a member.
        t, _ = _team_board()

        html = _as(t.owner).get(_access(t)).content.decode()

        assert "A private board keeps at least one member." not in html
        assert (
            reverse("boards:access_remove", kwargs={"board_id": t.board_id, "person_id": t.creator})
            in html
        )

    def test_a_team_the_person_may_not_give_is_refused_before_confirming(self) -> None:
        # Review 22200: no confirmation for a change that would be refused.
        t = team()
        s = squad(t)

        response = _as(t.creator).post(_visibility(t), {"visibility": "team", "team": s.team_id})

        html = response.content.decode()
        assert response.status_code == 422
        assert "Choose one of your teams." in html
        assert "will lose access" not in html
        assert _shape(t) == (WORKSPACE, None)


def _switcher(person_id: int, t: Team) -> str:
    url = reverse("boards:switcher_options", kwargs={"board_id": t.board_id})
    return _as(person_id).get(url + "?q=").content.decode()


@pytest.mark.integration
@pytest.mark.django_db
class TestTeamsOn:
    """K398.5: "New board" with a team, "Leader access" and the leader's
    banner."""

    def test_someone_in_one_team_gets_team_preselected(self) -> None:
        t = team()
        s = squad(t)

        html = _as(s.teammate).get(reverse("boards:new")).content.decode()

        assert 'name="visibility" value="team" checked' in html
        assert f'<option value="{s.team_id}" selected>Growth</option>' in html

    def test_someone_in_no_team_gets_workspace_and_no_team_choice(self) -> None:
        t = team()
        squad(t)

        html = _as(t.member).get(reverse("boards:new")).content.decode()

        assert 'name="visibility" value="workspace" checked' in html
        assert 'value="team"' not in html

    def test_someone_in_two_teams_gets_workspace_and_chooses(self) -> None:
        t = team()
        s = squad(t)
        dev = squad(t, "Dev")
        TeamMemberFactory.create(team_id=dev.team_id, person_id=s.teammate)

        html = _as(s.teammate).get(reverse("boards:new")).content.decode()

        assert 'name="visibility" value="workspace" checked' in html
        assert 'name="visibility" value="team"' in html
        assert " selected>" not in html

    def test_creates_a_team_board(self) -> None:
        t = team()
        s = squad(t)

        _as(s.teammate).post(
            reverse("boards:new"),
            {"name": "Ads", "template": "blank", "visibility": "team", "team": s.team_id},
        )

        board = Board.objects.get(name="Ads")
        assert (board.visibility, board.team_id) == (TEAM, s.team_id)

    def test_a_team_not_theirs_comes_back_on_the_form(self) -> None:
        t = team()
        s = squad(t)

        response = _as(t.member).post(
            reverse("boards:new"),
            {"name": "Ads", "template": "blank", "visibility": "team", "team": s.team_id},
        )

        assert response.status_code == 422
        assert "Choose one of your teams." in response.content.decode()
        assert not Board.objects.filter(name="Ads").exists()

    def test_a_leader_sees_the_private_boards_of_their_team_apart(self) -> None:
        t, s = _team_board(PRIVATE)

        switcher = _switcher(s.leader, t)
        page = _as(s.leader).get(_board_page(t), follow=True).content.decode()

        assert "Leader access" in switcher
        assert "Plans" in switcher.split("Leader access")[1]
        assert "You see this board as a leader of Growth." in page

    def test_a_teammate_on_a_team_board_sees_no_banner_nor_group(self) -> None:
        t, s = _team_board()

        page = _as(s.leader).get(_board_page(t), follow=True).content.decode()

        assert "Leader access" not in _switcher(s.leader, t)
        assert "You see this board as a leader" not in page

    def test_an_owner_outside_its_team_sees_a_team_board_as_owner(self) -> None:
        t, _ = _team_board()

        switcher = _switcher(t.owner, t)

        assert "Plans" in switcher.split("Owner access")[1]
