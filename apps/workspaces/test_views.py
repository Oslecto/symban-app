import re

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.gateways import workspace_token_gateway
from apps.agents.usecases import issue_workspace_token
from apps.oauth.factories import oauth_connection
from apps.workspaces._teams_helpers import crew
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory
from apps.workspaces.gateways import membership_gateway

MEMBERS = "/settings/members/"


class Team:
    """A workspace with an owner and a member, each with a signed-in client."""

    def __init__(self) -> None:
        self.workspace = WorkspaceFactory.create(name="Acme")
        self.owner = self._join("Olga", "Owner", "owner")
        self.member = self._join("Mia", "Member", "member")

    def _join(self, first: str, last: str, role: str) -> User:
        user = UserFactory.create(
            first_name=first, last_name=last, email=f"{first.lower()}@example.com"
        )
        MembershipFactory.create(user=user, workspace=self.workspace, role=role)
        return user

    def client(self, user: User) -> Client:
        client = Client()
        client.force_login(user)
        return client

    def roles(self) -> dict[int, str]:
        return {m.user_id: m.role for m in membership_gateway.list_members(self.workspace.pk)}


@pytest.fixture
def team(db: None) -> Team:
    return Team()


def _key(team: Team, user: User, label: str) -> int:
    return issue_workspace_token.execute(team.workspace.pk, label, Actor.person(user.pk)).id


def _dialog(html: str, user: User) -> str:
    match = re.search(rf'<dialog id="confirm-remove-{user.pk}".*?</dialog>', html, re.S)
    assert match is not None
    return match.group(0)


def _row(html: str, user: User) -> str:
    match = re.search(rf'<li data-member="{user.pk}".*?</li>', html, re.S)
    assert match is not None
    return match.group(0)


@pytest.mark.integration
class TestMembersPage:
    def test_needs_a_session(self, client: Client) -> None:
        response = client.get(MEMBERS)

        assert response.status_code == 302
        assert response["Location"].startswith("/login/")

    def test_lists_the_people_of_the_workspace_with_their_email(self, team: Team) -> None:
        MembershipFactory.create(user=UserFactory.create(first_name="Stranger"))

        html = team.client(team.member).get(MEMBERS).content.decode()

        assert "People in Acme." in html
        assert "Olga Owner" in html and "olga@example.com" in html
        assert "Mia Member" in html and "mia@example.com" in html
        assert "Stranger" not in html

    def test_each_row_leads_to_the_person_s_page_with_their_role(self, team: Team) -> None:
        html = team.client(team.owner).get(MEMBERS).content.decode()

        row = _row(html, team.member)
        assert f'<a href="/settings/members/{team.member.pk}/" class="agent-row">' in row
        assert ">Member</span>" in row
        assert ">Owner</span>" in _row(html, team.owner)

    def test_rows_change_nothing_even_for_an_owner(self, team: Team) -> None:
        # K420: roles and removal moved to the person's page.
        html = team.client(team.owner).get(MEMBERS).content.decode()

        assert "<select" not in _row(html, team.member)
        assert "/role/" not in html and "/remove/" not in html
        assert "confirm-remove" not in html

    def test_a_member_is_told_who_the_owners_are(self, team: Team) -> None:
        html = team.client(team.member).get(MEMBERS).content.decode()

        assert "Only owners can change roles or remove people. Owners: Olga Owner." in html

    def test_the_avatar_menu_links_to_it_and_marks_it(self, team: Team) -> None:
        html = team.client(team.member).get(MEMBERS).content.decode()

        assert re.search(r'<a href="/settings/members/" aria-current="page"[^>]*>Members</a>', html)


def _page(team: Team, viewer: User, person: User) -> str:
    response = team.client(viewer).get(f"{MEMBERS}{person.pk}/")
    assert response.status_code == 200
    return response.content.decode()


def _section(html: str, heading_id: str) -> str:
    match = re.search(rf'<section aria-labelledby="{heading_id}".*?</section>', html, re.S)
    assert match is not None
    return match.group(0)


@pytest.mark.integration
class TestMemberPage:
    """K420 (K409.6): a person's page under Members: their role in the
    workspace, their teams and, last, remove. Only an owner changes a role
    or removes someone, as on the list before."""

    def test_needs_a_session(self, client: Client, team: Team) -> None:
        response = client.get(f"{MEMBERS}{team.member.pk}/")

        assert response.status_code == 302
        assert response["Location"].startswith("/login/")

    def test_names_the_person_with_their_email_and_joining_date(self, team: Team) -> None:
        html = _page(team, team.owner, team.member)

        assert "<title>Mia Member · Members · Settings · Symban</title>" in html
        assert re.search(r"<h1[^>]*>Mia Member</h1>", html)
        assert "mia@example.com · joined" in html

    def test_the_account_menu_stays_the_viewer_s(self, team: Team) -> None:
        html = _page(team, team.owner, team.member)

        assert 'aria-label="Account menu for Olga Owner"' in html
        assert "Account menu for Mia Member" not in html

    def test_lives_under_members_in_the_hub(self, team: Team) -> None:
        html = _page(team, team.member, team.owner)

        nav = html[html.index('<nav aria-label="Settings"') :]
        assert re.search(
            r'<a href="/settings/members/" aria-current="true"', nav[: nav.index("</nav>")]
        )
        crumbs = html[html.index('<nav aria-label="Breadcrumb"') :]
        crumbs = crumbs[: crumbs.index("</nav>")]
        assert re.findall(r'<a href="([^"]+)"', crumbs) == ["/settings/", "/settings/members/"]
        assert (
            '<span aria-current="page" class="truncate font-semibold text-text">Olga Owner</span>'
            in crumbs
        )
        assert re.search(
            r'<a href="/settings/members/" class="[^"]*md:hidden[^"]*">\u2039 Members</a>', html
        )

    def test_an_owner_changes_the_role_then_removes_last(self, team: Team) -> None:
        html = _page(team, team.owner, team.member)

        role = _section(html, "member-role-heading")
        assert f'action="/members/{team.member.pk}/role/"' in role
        assert '<option value="member" selected>' in role
        remove = _section(html, "member-remove-heading")
        assert f'commandfor="confirm-remove-{team.member.pk}"' in remove
        assert f'action="/members/{team.member.pk}/remove/"' in html
        assert "Remove Mia Member?" in html
        assert html.index("member-role-heading") < html.index("member-teams-heading")
        assert html.index("member-teams-heading") < html.index("member-remove-heading")

    def test_a_member_reads_the_role_without_controls(self, team: Team) -> None:
        html = _page(team, team.member, team.owner)

        role = _section(html, "member-role-heading")
        assert ">Owner</span>" in role
        assert "Only owners change roles." in role
        assert "<select" not in html and "/role/" not in html
        assert "member-remove-heading" not in html and "confirm-remove" not in html

    def test_the_only_owner_s_role_is_locked_with_the_reason(self, team: Team) -> None:
        html = _page(team, team.owner, team.owner)

        role = _section(html, "member-role-heading")
        assert "disabled" in role
        assert "Last owner. Make someone else owner first." in role
        assert "/role/" not in html
        assert "member-remove-heading" not in html and "confirm-remove" not in html

    def test_an_owner_among_several_may_step_down_but_not_remove_themselves(
        self, team: Team
    ) -> None:
        MembershipFactory.create(workspace=team.workspace, role="owner")

        html = _page(team, team.owner, team.owner)

        assert f'action="/members/{team.owner.pk}/role/"' in _section(html, "member-role-heading")
        assert "Last owner" not in html
        assert "member-remove-heading" not in html and "confirm-remove" not in html

    def test_shows_the_person_s_teams_and_leads_to_teams(self, db: None) -> None:
        c = crew()
        client = Client()
        client.force_login(User.objects.get(pk=c.outsider))

        leader = client.get(f"{MEMBERS}{c.leader}/").content.decode()
        alone = client.get(f"{MEMBERS}{c.outsider}/").content.decode()

        teams = _section(leader, "member-teams-heading")
        assert "Growth · Leader" in teams
        assert 'href="/settings/teams/"' in teams
        assert "No team" in _section(alone, "member-teams-heading")

    def test_a_new_person_owns_the_workspace_made_for_them(self, db: None) -> None:
        user = UserFactory.create(first_name="Nina")
        client = Client()
        client.force_login(user)

        html = client.get(f"{MEMBERS}{user.pk}/").content.decode()

        assert "Last owner. Make someone else owner first." in html

    def test_a_person_of_another_workspace_is_not_found(self, team: Team) -> None:
        other = MembershipFactory.create()

        response = team.client(team.owner).get(f"{MEMBERS}{other.user_id}/")

        assert response.status_code == 404

    def test_only_get(self, team: Team) -> None:
        response = team.client(team.owner).post(f"{MEMBERS}{team.member.pk}/")

        assert response.status_code == 405


@pytest.mark.integration
class TestChangeRole:
    def test_an_owner_makes_a_member_an_owner(self, team: Team) -> None:
        client = team.client(team.owner)

        response = client.post(f"/members/{team.member.pk}/role/", {"role": "owner"}, follow=True)

        assert team.roles()[team.member.pk] == "owner"
        assert "Mia Member is now an owner." in response.content.decode()

    def test_a_member_is_forbidden(self, team: Team) -> None:
        response = team.client(team.member).post(
            f"/members/{team.owner.pk}/role/", {"role": "member"}
        )

        assert response.status_code == 403
        assert team.roles() == {team.owner.pk: "owner", team.member.pk: "member"}

    def test_a_person_of_another_workspace_is_not_found(self, team: Team) -> None:
        other = MembershipFactory.create()

        response = team.client(team.owner).post(
            f"/members/{other.user_id}/role/", {"role": "owner"}
        )

        assert response.status_code == 404
        other.refresh_from_db()
        assert other.role == "member"

    def test_lands_on_the_list_when_done(self, team: Team) -> None:
        response = team.client(team.owner).post(
            f"/members/{team.member.pk}/role/", {"role": "owner"}
        )

        assert (response.status_code, response["Location"]) == (302, MEMBERS)

    def test_the_last_owner_cannot_step_down(self, team: Team) -> None:
        response = team.client(team.owner).post(
            f"/members/{team.owner.pk}/role/", {"role": "member"}, follow=True
        )

        assert team.roles()[team.owner.pk] == "owner"
        assert response.redirect_chain == [(f"{MEMBERS}{team.owner.pk}/", 302)]
        assert (
            "The workspace needs at least one owner. Make someone else owner first."
            in response.content.decode()
        )

    def test_an_unknown_role_changes_nothing(self, team: Team) -> None:
        response = team.client(team.owner).post(
            f"/members/{team.member.pk}/role/", {"role": "admin"}, follow=True
        )

        assert team.roles()[team.member.pk] == "member"
        assert response.redirect_chain == [(f"{MEMBERS}{team.member.pk}/", 302)]
        assert "Choose Owner or Member." in response.content.decode()

    def test_only_post(self, team: Team) -> None:
        response = team.client(team.owner).get(f"/members/{team.member.pk}/role/")

        assert response.status_code == 405


@pytest.mark.integration
class TestRemove:
    def test_an_owner_removes_a_member(self, team: Team) -> None:
        connection = oauth_connection(team.workspace.pk, team.member.pk)

        response = team.client(team.owner).post(f"/members/{team.member.pk}/remove/", follow=True)

        assert team.roles() == {team.owner.pk: "owner"}
        assert response.redirect_chain == [(MEMBERS, 302)]
        assert "Mia Member was removed from the workspace." in response.content.decode()
        connection.refresh_from_db()
        assert connection.revoked_at is not None

    def test_the_removed_person_loses_access_at_once(self, team: Team) -> None:
        removed = team.client(team.member)
        team.client(team.owner).post(f"/members/{team.member.pk}/remove/")

        html = removed.get(MEMBERS).content.decode()

        assert "Olga Owner" not in html
        assert "People in Mia Member&#x27;s workspace." in html

    def test_a_member_is_forbidden(self, team: Team) -> None:
        response = team.client(team.member).post(f"/members/{team.owner.pk}/remove/")

        assert response.status_code == 403
        assert set(team.roles()) == {team.owner.pk, team.member.pk}

    def test_a_person_of_another_workspace_is_not_found(self, team: Team) -> None:
        other = MembershipFactory.create()

        response = team.client(team.owner).post(f"/members/{other.user_id}/remove/")

        assert response.status_code == 404
        assert membership_gateway.find_workspace_of(other.user_id) == other.workspace

    def test_an_owner_cannot_remove_themselves(self, team: Team) -> None:
        response = team.client(team.owner).post(f"/members/{team.owner.pk}/remove/", follow=True)

        assert team.roles()[team.owner.pk] == "owner"
        assert response.redirect_chain == [(f"{MEMBERS}{team.owner.pk}/", 302)]
        assert "You cannot remove yourself from the workspace." in response.content.decode()

    def test_only_post(self, team: Team) -> None:
        response = team.client(team.owner).get(f"/members/{team.member.pk}/remove/")

        assert response.status_code == 405


@pytest.mark.integration
class TestRemoveWarnsWhatKeepsWorking:
    """K143: removing a person revokes their OAuth connections only. The
    confirmation names the access keys they created, which keep working."""

    def test_lists_the_access_keys_the_person_created_and_only_theirs(self, team: Team) -> None:
        used = _key(team, team.member, "Claude desktop")
        workspace_token_gateway.mark_used(used)
        _key(team, team.member, "n8n automations")
        _key(team, team.owner, "Owner laptop")
        oauth_connection(team.workspace.pk, team.member.pk)  # revoked on removal

        html = _page(team, team.owner, team.member)

        dialog = _dialog(html, team.member)
        assert "These 2 access keys they created keep working" in dialog
        assert re.search(r"Claude desktop</p>\s*<p[^>]*>Last used 0\xa0minutes ago</p>", dialog)
        assert re.search(r"n8n automations</p>\s*<p[^>]*>Never used</p>", dialog)
        assert "Owner laptop" not in dialog
        assert "sym_" not in html
        assert "Agent tokens they generated keep working too." in dialog
        assert 'href="/settings/connect-ai/"' in dialog and 'href="/agents/"' in dialog
        assert f'aria-describedby="confirm-remove-{team.member.pk}-body ' in dialog
        assert f'id="confirm-remove-{team.member.pk}-tokens"' in dialog

    def test_one_key_reads_in_the_singular(self, team: Team) -> None:
        _key(team, team.member, "Claude desktop")

        html = _page(team, team.owner, team.member)

        assert "This access key they created keeps working" in _dialog(html, team.member)

    def test_without_keys_only_agent_tokens_are_mentioned(self, team: Team) -> None:
        oauth_connection(team.workspace.pk, team.member.pk)

        html = _page(team, team.owner, team.member)

        dialog = _dialog(html, team.member)
        assert "access key" not in dialog
        assert "Agent tokens they generated keep working" in dialog
        assert "Symban doesn't record who generated them." in dialog
        assert 'href="/agents/"' in dialog and "/settings/connect-ai/" not in dialog

    def test_a_member_never_gets_the_keys(self, team: Team) -> None:
        _key(team, team.member, "Claude desktop")
        _key(team, team.owner, "Owner laptop")

        response = team.client(team.member).get(f"{MEMBERS}{team.member.pk}/")

        html = response.content.decode()
        assert "Claude desktop" not in html and "Owner laptop" not in html
        assert response.context["keys"] == []
        assert "keep working" not in html and "keeps working" not in html
