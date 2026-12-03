from typing import TYPE_CHECKING, Any

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from oauth2_provider.models import AccessToken, set_token_value

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.entities import AgentData
from apps.agents.domain.exceptions import (
    CredentialsNeedAPerson,
    InvalidToken,
    InvalidTokenLabel,
    WorkspaceTokenNotFound,
)
from apps.agents.domain.tokens import hash_token
from apps.agents.factories import AgentFactory
from apps.agents.models import AgentToken, WorkspaceToken
from apps.agents.usecases import (
    authenticate_token,
    create_agent,
    generate_agent_token,
    issue_workspace_token,
    list_workspace_tokens,
    revoke_workspace_token,
    rotate_workspace_token,
)
from apps.boards.factories import BoardFactory
from apps.oauth.factories import ApplicationFactory, access_token, oauth_connection
from apps.oauth.gateways import oauth_token_gateway
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person
from apps.workspaces.models import Membership

if TYPE_CHECKING:
    from apps.workspaces.models import Workspace


@pytest.fixture
def workspace(db: None) -> "Workspace":
    # With a board: an agent needs one (K57.1).
    return BoardFactory.create().workspace


@pytest.fixture
def person() -> Actor:
    return a_person()


@pytest.mark.integration
@pytest.mark.django_db
class TestIssueWorkspaceToken:
    def test_returns_the_raw_token_once_and_stores_only_its_hash(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        issued = issue_workspace_token.execute(workspace.id, "  Claude desktop ", person)

        row = WorkspaceToken.objects.get()
        assert issued.id == row.id
        assert issued.raw.startswith("sym_") and len(issued.raw) > 40
        assert (row.token_hash, row.prefix) == (hash_token(issued.raw), issued.raw[:10])
        assert (row.workspace_id, row.label, row.created_by_id) == (
            workspace.id,
            "Claude desktop",
            person.id,
        )
        assert row.revoked_at is None
        assert issued.raw not in {row.prefix, row.token_hash, row.label}

    def test_the_raw_token_authenticates_the_workspace_without_an_agent(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        issued = issue_workspace_token.execute(workspace.id, "", person)

        # K209: the person who issued it is who analytics counts the agent under.
        assert authenticate_token.execute(issued.raw) == AuthContext.for_workspace_token(
            workspace.id, issued.id, person_id=person.id
        )

    def test_many_tokens_work_at_once(self, workspace: "Workspace", person: Actor) -> None:
        # One per MCP connection (several AIs); issuing one never revokes another.
        first = issue_workspace_token.execute(workspace.id, "Claude", person)
        second = issue_workspace_token.execute(workspace.id, "Codex", person)

        assert first.id != second.id and first.raw != second.raw
        assert authenticate_token.execute(first.raw).credential_id == first.id
        assert authenticate_token.execute(second.raw).credential_id == second.id
        assert WorkspaceToken.objects.filter(revoked_at__isnull=True).count() == 2

    def test_a_bad_label_stores_nothing(self, workspace: "Workspace", person: Actor) -> None:
        with pytest.raises(InvalidTokenLabel):
            issue_workspace_token.execute(workspace.id, "a\x00b", person)

        assert WorkspaceToken.objects.count() == 0

    def test_an_agent_cannot_issue_one(self, workspace: "Workspace") -> None:
        agent = AgentFactory.create(workspace=workspace)

        with pytest.raises(CredentialsNeedAPerson):
            issue_workspace_token.execute(workspace.id, "", Actor.agent(agent.id))

        assert WorkspaceToken.objects.count() == 0


@pytest.mark.integration
@pytest.mark.django_db
class TestRevokeWorkspaceToken:
    def test_revokes_that_token_and_leaves_its_siblings_working(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        doomed = issue_workspace_token.execute(workspace.id, "old laptop", person)
        kept = issue_workspace_token.execute(workspace.id, "Claude", person)

        revoke_workspace_token.execute(workspace.id, doomed.id, person)

        with pytest.raises(InvalidToken):
            authenticate_token.execute(doomed.raw)
        assert authenticate_token.execute(kept.raw).credential_id == kept.id
        row = WorkspaceToken.objects.get(id=doomed.id)
        assert row.revoked_at is not None and row.revoked_by_id == person.id

    def test_idempotent_revoke_keeps_the_first_revocation(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        issued = issue_workspace_token.execute(workspace.id, "", person)
        revoke_workspace_token.execute(workspace.id, issued.id, person)
        first = WorkspaceToken.objects.values_list("revoked_at", "revoked_by_id").get()

        revoke_workspace_token.execute(workspace.id, issued.id, a_person())

        assert WorkspaceToken.objects.values_list("revoked_at", "revoked_by_id").get() == first

    def test_rejects_another_workspaces_token(self, workspace: "Workspace", person: Actor) -> None:
        theirs = issue_workspace_token.execute(WorkspaceFactory.create().id, "", person)

        with pytest.raises(WorkspaceTokenNotFound):
            revoke_workspace_token.execute(workspace.id, theirs.id, person)

        assert authenticate_token.execute(theirs.raw).credential_id == theirs.id

    def test_an_agent_cannot_revoke_one(self, workspace: "Workspace", person: Actor) -> None:
        issued = issue_workspace_token.execute(workspace.id, "", person)
        agent = AgentFactory.create(workspace=workspace)

        with pytest.raises(CredentialsNeedAPerson):
            revoke_workspace_token.execute(workspace.id, issued.id, Actor.agent(agent.id))

        assert authenticate_token.execute(issued.raw).credential_id == issued.id


@pytest.mark.integration
@pytest.mark.django_db
class TestRotateWorkspaceToken:
    def test_replaces_that_token_only(self, workspace: "Workspace", person: Actor) -> None:
        old = issue_workspace_token.execute(workspace.id, "Claude", person)
        sibling = issue_workspace_token.execute(workspace.id, "Codex", person)

        new = rotate_workspace_token.execute(workspace.id, old.id, person)

        assert new.id not in {old.id, sibling.id} and new.raw != old.raw
        with pytest.raises(InvalidToken):
            authenticate_token.execute(old.raw)
        assert authenticate_token.execute(new.raw) == AuthContext.for_workspace_token(
            workspace.id, new.id, person_id=person.id
        )
        assert authenticate_token.execute(sibling.raw).credential_id == sibling.id
        replacement = WorkspaceToken.objects.get(id=new.id)
        assert (replacement.label, replacement.created_by_id) == ("Claude", person.id)
        assert WorkspaceToken.objects.get(id=old.id).revoked_by_id == person.id

    def test_replay_does_not_mint_a_second_replacement(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        # A double-submitted Rotate: the old id is gone, so the replay is refused.
        old = issue_workspace_token.execute(workspace.id, "", person)
        rotate_workspace_token.execute(workspace.id, old.id, person)

        with pytest.raises(WorkspaceTokenNotFound):
            rotate_workspace_token.execute(workspace.id, old.id, person)

        assert WorkspaceToken.objects.filter(revoked_at__isnull=True).count() == 1

    def test_rejects_another_workspaces_token(self, workspace: "Workspace", person: Actor) -> None:
        theirs = issue_workspace_token.execute(WorkspaceFactory.create().id, "", person)

        with pytest.raises(WorkspaceTokenNotFound):
            rotate_workspace_token.execute(workspace.id, theirs.id, person)

        assert WorkspaceToken.objects.count() == 1

    def test_refuses_an_oauth_connection(self, workspace: "Workspace", person: Actor) -> None:
        # K107 D19: an OAuth connection has no token of its own to replace;
        # the client refreshes its tokens itself.
        connection = oauth_connection(workspace.id, person.id)

        with pytest.raises(WorkspaceTokenNotFound):
            rotate_workspace_token.execute(workspace.id, connection.id, person)

        assert list(WorkspaceToken.objects.values_list("id", "revoked_at")) == [
            (connection.id, None)
        ]

    def test_an_agent_cannot_rotate_one(self, workspace: "Workspace", person: Actor) -> None:
        issued = issue_workspace_token.execute(workspace.id, "", person)
        agent = AgentFactory.create(workspace=workspace)

        with pytest.raises(CredentialsNeedAPerson):
            rotate_workspace_token.execute(workspace.id, issued.id, Actor.agent(agent.id))

        assert WorkspaceToken.objects.count() == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestListWorkspaceTokens:
    def test_lists_the_working_tokens_of_the_workspace_oldest_first(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        first = issue_workspace_token.execute(workspace.id, "Claude", person)
        revoked = issue_workspace_token.execute(workspace.id, "gone", person)
        revoke_workspace_token.execute(workspace.id, revoked.id, person)
        last = issue_workspace_token.execute(workspace.id, "Codex", person)
        issue_workspace_token.execute(WorkspaceFactory.create().id, "theirs", person)
        oauth_connection(workspace.id, person.id)  # K107: listed apart, has no prefix

        tokens = list_workspace_tokens.execute(workspace.id)

        assert [(t.id, t.label, t.prefix) for t in tokens] == [
            (first.id, "Claude", first.raw[:10]),
            (last.id, "Codex", last.raw[:10]),
        ]


@pytest.mark.integration
@pytest.mark.django_db
class TestAuthenticateToken:
    def test_an_agent_token_authenticates_its_agent(self, workspace: "Workspace") -> None:
        agent = AgentFactory.create(workspace=workspace)
        raw = generate_agent_token.execute(workspace.id, agent.id)

        auth = authenticate_token.execute(raw)

        token = AgentToken.objects.get(agent=agent)
        assert auth == AuthContext.for_agent_token(workspace.id, token.id, agent.id)

    def test_agent_and_workspace_tokens_coexist(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        agent = AgentFactory.create(workspace=workspace)
        agent_raw = generate_agent_token.execute(workspace.id, agent.id)
        shared = issue_workspace_token.execute(workspace.id, "", person)

        assert authenticate_token.execute(agent_raw).agent_id == agent.id
        assert authenticate_token.execute(shared.raw).agent_id is None
        # Rotating the shared token leaves the agent's own token alone.
        rotate_workspace_token.execute(workspace.id, shared.id, person)
        assert authenticate_token.execute(agent_raw).agent_id == agent.id

    def test_rejects_an_unknown_token_with_one_message(self, workspace: "Workspace") -> None:
        with pytest.raises(InvalidToken, match=r"^Invalid or revoked token\.$"):
            authenticate_token.execute("sym_not-a-real-token")

    def test_records_when_a_workspace_token_was_last_used(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        issued = issue_workspace_token.execute(workspace.id, "", person)
        assert WorkspaceToken.objects.get().last_used_at is None

        authenticate_token.execute(issued.raw)

        assert WorkspaceToken.objects.get().last_used_at is not None


@pytest.mark.integration
@pytest.mark.django_db
class TestAuthenticateOAuthToken:
    """K107: a `symo_` access token authenticates as the OAuth connection its
    client and person resolve to: scope workspace, no agent."""

    @pytest.fixture
    def person(self, workspace: "Workspace") -> Actor:
        # The approving person is a member of the connection's workspace.
        return Actor.person(MembershipFactory.create(workspace=workspace).user_id)

    def test_authenticates_the_connection_and_its_workspace(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        connection = oauth_connection(workspace.id, person.id)
        raw = access_token(connection)

        auth = authenticate_token.execute(raw)

        # K209: the approving person, read off the same row.
        assert auth == AuthContext.for_oauth(workspace.id, connection.id, person_id=person.id)
        assert WorkspaceToken.objects.get(id=connection.id).last_used_at is not None

    def test_a_token_bound_to_the_mcp_resource_is_accepted(
        self, workspace: "Workspace", person: Actor, settings: Any
    ) -> None:
        connection = oauth_connection(workspace.id, person.id)
        raw = access_token(connection, resource=[f"{settings.PUBLIC_BASE_URL}/mcp"])

        assert authenticate_token.execute(raw).credential_id == connection.id

    @pytest.mark.parametrize(
        "spoil",
        [
            pytest.param({"expires_in": -1}, id="expired"),
            pytest.param({"resource": ["https://other.example.com/api"]}, id="other-resource"),
        ],
    )
    def test_rejects_an_expired_or_foreign_token(
        self, workspace: "Workspace", person: Actor, spoil: dict[str, Any]
    ) -> None:
        raw = access_token(oauth_connection(workspace.id, person.id), **spoil)

        with pytest.raises(InvalidToken):
            authenticate_token.execute(raw)

    def test_rejects_the_token_of_a_revoked_connection(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        connection = oauth_connection(workspace.id, person.id)
        raw = access_token(connection)
        WorkspaceToken.objects.filter(id=connection.id).update(revoked_at=timezone.now())

        with pytest.raises(InvalidToken):
            authenticate_token.execute(raw)

    def test_rejects_a_token_whose_person_never_approved_the_client(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        # Another person's live connection to the same client is not theirs.
        application = ApplicationFactory.create()
        oauth_connection(workspace.id, person.id, application)
        stranger = oauth_connection(workspace.id, a_person().id, application)
        raw = access_token(stranger)
        WorkspaceToken.objects.filter(id=stranger.id).update(revoked_at=timezone.now())

        with pytest.raises(InvalidToken):
            authenticate_token.execute(raw)

    def test_rejects_a_token_with_no_person(self, workspace: "Workspace", person: Actor) -> None:
        # Review of #192: a client_credentials token has no user, and a
        # connection whose approver was deleted has no created_by. NULL must
        # never match NULL.
        connection = oauth_connection(workspace.id, person.id)
        raw = access_token(connection)
        AccessToken.objects.update(user=None)
        WorkspaceToken.objects.filter(id=connection.id).update(created_by=None)

        with pytest.raises(InvalidToken):
            authenticate_token.execute(raw)

    def test_rejects_the_token_of_a_deactivated_person(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        raw = access_token(oauth_connection(workspace.id, person.id))
        User.objects.filter(pk=person.id).update(is_active=False)

        with pytest.raises(InvalidToken):
            authenticate_token.execute(raw)

    def test_rejects_the_token_of_a_person_who_left_the_workspace(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        raw = access_token(oauth_connection(workspace.id, person.id))
        Membership.objects.filter(user_id=person.id).update(workspace=WorkspaceFactory.create())

        with pytest.raises(InvalidToken):
            authenticate_token.execute(raw)

    def test_rejects_a_token_without_the_mcp_scope(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        raw = access_token(oauth_connection(workspace.id, person.id), scope="read write")

        with pytest.raises(InvalidToken):
            authenticate_token.execute(raw)

    def test_rejects_an_unknown_oauth_token_with_the_same_message(
        self, workspace: "Workspace"
    ) -> None:
        with pytest.raises(InvalidToken, match=r"^Invalid or revoked token\.$"):
            authenticate_token.execute("symo_not-a-real-token")

    def test_an_oauth_token_never_reaches_the_static_tables(
        self, workspace: "Workspace", person: Actor
    ) -> None:
        # Routed by prefix: a static token's hash can never match a symo_ one.
        issued = issue_workspace_token.execute(workspace.id, "", person)

        with pytest.raises(InvalidToken):
            authenticate_token.execute("symo_" + issued.raw.removeprefix("sym_"))


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentsNeedNoToken:
    def test_creating_an_agent_issues_no_credential(self, workspace: "Workspace") -> None:
        # Sharing MCP is optional: an agent can exist with no token and no
        # webhook (operated elsewhere, or not connected yet).
        agent = create_agent.execute(workspace.id, AgentData(name="Offline", color="orange"))

        assert AgentToken.objects.filter(agent_id=agent.pk).count() == 0
        assert WorkspaceToken.objects.count() == 0
        assert (agent.webhook_url, agent.webhook_secret) == ("", "")


@pytest.mark.integration
@pytest.mark.django_db
class TestOldSchemesAreRefused:
    """K116.2: tokens issued under the kanban.ia schemes (`kia_`, `kiao_`)
    stop working, even while their rows are still stored."""

    def test_a_stored_kia_workspace_token_is_refused(self, workspace: "Workspace") -> None:
        issued = issue_workspace_token.execute(workspace.id, "", a_person())
        old = "kia_" + issued.raw.removeprefix("sym_")
        WorkspaceToken.objects.filter(token_hash=hash_token(issued.raw)).update(
            token_hash=hash_token(old)
        )

        with pytest.raises(InvalidToken):
            authenticate_token.execute(old)

    def test_a_stored_kia_agent_token_is_refused(self, workspace: "Workspace") -> None:
        agent = AgentFactory.create(workspace=workspace)
        raw = generate_agent_token.execute(workspace.id, agent.id)
        old = "kia_" + raw.removeprefix("sym_")
        AgentToken.objects.filter(agent=agent).update(token_hash=hash_token(old))

        with pytest.raises(InvalidToken):
            authenticate_token.execute(old)

    def test_a_live_kiao_access_token_is_refused_by_prefix_routing(
        self, workspace: "Workspace"
    ) -> None:
        # The row is live and its checksum matches, so only the routing
        # (`symo_` alone reaches the OAuth lookup) refuses it. Accepting
        # `kiao_` there again would turn this red.
        person = Actor.person(MembershipFactory.create(workspace=workspace).user_id)
        raw = access_token(oauth_connection(workspace.id, person.id))
        old = "kiao_" + raw.removeprefix("symo_")
        token = AccessToken.objects.get()
        set_token_value(token, old)
        token.save()

        assert oauth_token_gateway.find_live_access_token(old) is not None
        with pytest.raises(InvalidToken):
            authenticate_token.execute(old)
