import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import (
    MAX_TOKEN_LABEL_LENGTH,
    AuthContext,
    CredentialKind,
    change_credential,
    credential_provenance,
    normalize_token_label,
    require_person,
    status_via_credential,
)
from apps.agents.domain.exceptions import CredentialsNeedAPerson, InvalidTokenLabel
from apps.boards.domain.access import Viewer


@pytest.mark.unit
class TestAuthContext:
    def test_an_agent_token_authenticates_its_agent_and_workspace(self) -> None:
        auth = AuthContext.for_agent_token(workspace_id=3, token_id=12, agent_id=7)

        assert auth == AuthContext(3, CredentialKind.AGENT_TOKEN, 12, 7)
        assert auth.scope == "agent"

    def test_a_workspace_token_authenticates_the_workspace_without_an_agent(self) -> None:
        auth = AuthContext.for_workspace_token(workspace_id=3, token_id=5)

        assert auth == AuthContext(3, CredentialKind.WORKSPACE_TOKEN, 5, None)
        assert auth.scope == "workspace"

    def test_an_oauth_connection_authenticates_the_workspace_without_an_agent(self) -> None:
        # K107: an OAuth access token reaches the workspace like a workspace
        # token; its credential id is the connection, stable across refreshes.
        auth = AuthContext.for_oauth(workspace_id=3, connection_id=9)

        assert auth == AuthContext(3, CredentialKind.OAUTH, 9, None)
        assert auth.scope == "workspace"

    def test_an_oauth_connection_naming_an_agent_cannot_exist(self) -> None:
        with pytest.raises(ValueError, match="workspace token names no agent"):
            AuthContext(3, CredentialKind.OAUTH, 9, 7)

    def test_an_agent_token_without_its_agent_cannot_exist(self) -> None:
        with pytest.raises(ValueError, match="agent token always names its agent"):
            AuthContext(3, CredentialKind.AGENT_TOKEN, 12, None)

    def test_a_workspace_token_naming_an_agent_cannot_exist(self) -> None:
        # Acting as an agent through a workspace token is per call (as_agent,
        # K31.2), never a property of the credential.
        with pytest.raises(ValueError, match="workspace token names no agent"):
            AuthContext(3, CredentialKind.WORKSPACE_TOKEN, 5, 7)

    def test_a_workspace_credential_names_the_person_behind_it(self) -> None:
        # K209: who issued the token or approved the connection, so analytics
        # counts the agent under that person.
        assert AuthContext.for_workspace_token(3, 5, person_id=2).person_id == 2
        assert AuthContext.for_oauth(3, 9, person_id=2).person_id == 2

    def test_an_agent_token_has_no_person_behind_it(self) -> None:
        with pytest.raises(ValueError, match="agent token names no person"):
            AuthContext(3, CredentialKind.AGENT_TOKEN, 12, 7, person_id=2)


@pytest.mark.unit
class TestCredentialProvenance:
    def test_names_the_source_and_the_credential_of_an_agent_entry(self) -> None:
        auth = AuthContext.for_agent_token(workspace_id=3, token_id=12, agent_id=7)

        assert credential_provenance(auth, Actor.agent(7)) == {
            "source": "mcp",
            "credential": {"kind": "agent_token", "id": 12},
        }

    def test_names_a_workspace_token_the_same_way(self) -> None:
        auth = AuthContext.for_workspace_token(workspace_id=3, token_id=5)

        assert credential_provenance(auth, Actor.agent(7)) == {
            "source": "mcp",
            "credential": {"kind": "workspace_token", "id": 5},
        }

    def test_leaves_system_entries_alone(self) -> None:
        # A job run inline during the call (django-q sync) writes as the system.
        auth = AuthContext.for_agent_token(workspace_id=3, token_id=12, agent_id=7)

        assert credential_provenance(auth, None) == {}

    def test_leaves_entries_by_a_person_alone(self) -> None:
        auth = AuthContext.for_agent_token(workspace_id=3, token_id=12, agent_id=7)

        assert credential_provenance(auth, Actor.person(4)) == {}

    def test_outside_an_mcp_call_there_is_no_provenance(self) -> None:
        assert credential_provenance(None, Actor.agent(7)) == {}


@pytest.mark.unit
class TestStatusViaCredential:
    """K240: the connection an agent's status change came through."""

    def test_an_oauth_connection_is_the_via(self) -> None:
        auth = AuthContext.for_oauth(workspace_id=3, connection_id=10)

        assert status_via_credential(auth, Actor.agent(7)) == 10

    def test_a_workspace_token_is_the_via(self) -> None:
        auth = AuthContext.for_workspace_token(workspace_id=3, token_id=5)

        assert status_via_credential(auth, Actor.agent(7)) == 5

    def test_an_agent_token_is_the_agent_itself_so_there_is_none(self) -> None:
        auth = AuthContext.for_agent_token(workspace_id=3, token_id=12, agent_id=7)

        assert status_via_credential(auth, Actor.agent(7)) is None

    def test_the_system_has_none(self) -> None:
        auth = AuthContext.for_oauth(workspace_id=3, connection_id=10)

        assert status_via_credential(auth, None) is None

    def test_outside_an_mcp_call_there_is_none(self) -> None:
        assert status_via_credential(None, Actor.agent(7)) is None


@pytest.mark.unit
class TestChangeCredential:
    """K65.2: a workspace webhook change with no actor names the credential."""

    def test_names_a_workspace_token_that_acted_as_no_agent(self) -> None:
        auth = AuthContext.for_workspace_token(workspace_id=3, token_id=5)

        assert change_credential(auth, None) == {"kind": "workspace_token", "id": 5}

    def test_an_acting_agent_is_named_by_the_actor_instead(self) -> None:
        auth = AuthContext.for_workspace_token(workspace_id=3, token_id=5)

        assert change_credential(auth, Actor.agent(7)) is None

    def test_outside_an_mcp_call_there_is_none(self) -> None:
        assert change_credential(None, None) is None


@pytest.mark.unit
class TestNormalizeTokenLabel:
    def test_strips_surrounding_whitespace(self) -> None:
        assert normalize_token_label("  Claude desktop \n") == "Claude desktop"

    def test_a_label_is_optional(self) -> None:
        assert normalize_token_label("   ") == ""

    def test_accepts_the_longest_label(self) -> None:
        label = "x" * MAX_TOKEN_LABEL_LENGTH

        assert normalize_token_label(label) == label

    def test_rejects_a_longer_label_without_quoting_it(self) -> None:
        with pytest.raises(InvalidTokenLabel) as raised:
            normalize_token_label("y" * (MAX_TOKEN_LABEL_LENGTH + 1))

        assert str(raised.value) == "Label must be at most 40 characters."

    @pytest.mark.parametrize("char", ["\x00", "\x07", "\x1b", "​", "‮", "\t"])
    def test_rejects_control_and_invisible_characters(self, char: str) -> None:
        with pytest.raises(InvalidTokenLabel) as raised:
            normalize_token_label(f"Claude{char}desktop")

        assert str(raised.value) == "Label cannot contain control or invisible characters."


@pytest.mark.unit
class TestRequirePerson:
    def test_returns_the_person_id(self) -> None:
        assert require_person(Actor.person(4)) == 4

    def test_refuses_an_agent(self) -> None:
        # ADR-001, Exceptions: credentials are minted, rotated and revoked by
        # people. The parity gate keeps tools away; this keeps the use case
        # honest if someone wires one anyway.
        with pytest.raises(CredentialsNeedAPerson):
            require_person(Actor.agent(7))

    def test_refuses_an_integration(self) -> None:
        # K134.3: an integration is not a person either; it never mints the
        # secret it is checked with.
        with pytest.raises(CredentialsNeedAPerson):
            require_person(Actor.integration(7))


@pytest.mark.unit
class TestViewer:
    """K395.3: who a credential reads and writes as, for the access checks."""

    def test_a_workspace_credential_is_its_person(self) -> None:
        auth = AuthContext.for_oauth(3, 9, person_id=12)

        assert auth.viewer == Viewer(3, person_id=12, agent_id=None)

    def test_an_agent_token_is_its_agent(self) -> None:
        assert AuthContext.for_agent_token(3, 9, 7).viewer == Viewer(3, person_id=None, agent_id=7)
