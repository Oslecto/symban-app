"""K209: agent_connected goes out once per agent, on the first MCP call that
names it, with is_first_agent_in_workspace true for one agent per workspace."""

import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import pytest
from django.db import connection, connections, transaction
from django.test.utils import CaptureQueriesContext

from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.agents.usecases import issue_workspace_token
from apps.analytics.models import Milestone, OutboxEvent
from apps.analytics.usecases import record_agent_connected
from apps.boards.factories import BoardFactory
from apps.lifecycle._onboarding_helpers import a_signed_up_owner, milestone_events, onboarding_on
from apps.oauth.factories import ApplicationFactory, oauth_connection
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent
    from apps.workspaces.models import Workspace


@pytest.fixture
def workspace(db: None) -> "Workspace":
    return BoardFactory.create(name="Roadmap", workspace__name="Acme").workspace


def _agent(workspace: "Workspace", **fields: str) -> "Agent":
    return AgentFactory.create(workspace=workspace, **fields)


def _oauth(workspace: "Workspace", client: str = "Claude") -> AuthContext:
    person_id = MembershipFactory.create(workspace=workspace).user_id
    row = oauth_connection(workspace.id, person_id, ApplicationFactory.create(name=client))
    return AuthContext.for_oauth(workspace.id, row.id, person_id=person_id)


def _sent() -> list[dict[str, Any]]:
    """The outbox payloads, oldest first. Any: Amplitude's JSON shape."""
    return [row.payload for row in OutboxEvent.objects.order_by("pk")]


def _milestones() -> set[tuple[str, int]]:
    return set(Milestone.objects.values_list("kind", "subject_id"))


@pytest.mark.integration
@pytest.mark.django_db
class TestRecordAgentConnected:
    def test_an_oauth_connection_sends_the_event_under_its_person(
        self, workspace: "Workspace", amplitude_on: str
    ) -> None:
        agent = _agent(workspace, name="Dev")
        auth = _oauth(workspace, client="Claude")

        record_agent_connected.execute(auth, agent.id)

        [payload] = _sent()
        assert (payload["event_type"], payload["user_id"]) == (
            "agent_connected",
            str(auth.person_id),
        )
        assert payload["event_properties"] == {
            "agent_id": agent.id,
            "board_id": agent.board_id,
            "auth_kind": "oauth",
            "mcp_client": "Claude",
            "is_first_agent_in_workspace": True,
            "workspace_id": workspace.id,
            "actor_kind": "agent",
            "workspace_name": "Acme",
            "board_name": "Roadmap",
            "agent_name": "Dev",
        }

    def test_replay_sends_one_event_and_keeps_one_milestone_each(
        self, workspace: "Workspace", amplitude_on: str
    ) -> None:
        agent = _agent(workspace)
        auth = _oauth(workspace)

        record_agent_connected.execute(auth, agent.id)
        record_agent_connected.execute(auth, agent.id)

        assert len(_sent()) == 1
        assert _milestones() == {
            ("agent_connected", agent.id),
            ("workspace_first_agent", workspace.id),
        }

    def test_the_next_agent_of_the_workspace_is_not_the_first(
        self, workspace: "Workspace", amplitude_on: str
    ) -> None:
        first, second = _agent(workspace), _agent(workspace)
        auth = _oauth(workspace)

        record_agent_connected.execute(auth, first.id)
        record_agent_connected.execute(auth, second.id)

        firsts = [p["event_properties"]["is_first_agent_in_workspace"] for p in _sent()]
        assert firsts == [True, False]

    def test_a_static_workspace_token_is_token_and_sends_no_client(
        self, workspace: "Workspace", amplitude_on: str
    ) -> None:
        person = a_person()
        issued = issue_workspace_token.execute(workspace.id, "Ana's laptop", person)
        auth = AuthContext.for_workspace_token(workspace.id, issued.id, person_id=person.id)
        agent = _agent(workspace)

        record_agent_connected.execute(auth, agent.id)

        [payload] = _sent()
        assert payload["user_id"] == str(person.id)
        assert payload["event_properties"]["auth_kind"] == "token"
        assert "mcp_client" not in payload["event_properties"]

    def test_an_agent_token_counts_under_the_workspaces_oldest_owner(
        self, workspace: "Workspace", amplitude_on: str
    ) -> None:
        MembershipFactory.create(workspace=workspace)
        owner = MembershipFactory.create(workspace=workspace, role=Role.OWNER)
        MembershipFactory.create(workspace=workspace, role=Role.OWNER)
        agent = _agent(workspace)

        record_agent_connected.execute(
            AuthContext.for_agent_token(workspace.id, 1, agent.id), agent.id
        )

        [payload] = _sent()
        assert (payload["user_id"], payload.get("device_id")) == (str(owner.user_id), None)
        assert (
            payload["event_properties"]["actor_kind"],
            payload["event_properties"]["agent_id"],
            payload["event_properties"]["auth_kind"],
        ) == ("agent", agent.id, "token")

    def test_an_agent_token_without_an_owner_counts_under_the_agent_as_a_device(
        self, workspace: "Workspace", amplitude_on: str
    ) -> None:
        agent = _agent(workspace)

        record_agent_connected.execute(
            AuthContext.for_agent_token(workspace.id, 1, agent.id), agent.id
        )

        [payload] = _sent()
        assert ("user_id" in payload, payload["device_id"]) == (False, f"agent-{agent.id}")
        assert payload["event_properties"]["auth_kind"] == "token"

    def test_an_agent_already_connected_costs_one_query(
        self,
        workspace: "Workspace",
        amplitude_on: str,
        django_assert_num_queries: Any,
    ) -> None:
        # Every MCP call that names an agent runs this: the common case is one
        # indexed lookup, no transaction. Any: pytest-django's fixture is untyped.
        agent = _agent(workspace)
        auth = _oauth(workspace)
        record_agent_connected.execute(auth, agent.id)

        with django_assert_num_queries(1):
            record_agent_connected.execute(auth, agent.id)

    def test_without_the_key_no_name_is_read(self, workspace: "Workspace") -> None:
        # The milestones are claimed; the names and the owner are read only
        # when the event goes out.
        agent = _agent(workspace)

        with CaptureQueriesContext(connection) as queries:
            record_agent_connected.execute(
                AuthContext.for_agent_token(workspace.id, 1, agent.id), agent.id
            )

        tables = " ".join(q["sql"] for q in queries)
        assert "analytics_milestone" in tables
        assert not {"workspaces_workspace", "workspaces_membership", "boards_board"} & set(
            tables.replace('"', " ").split()
        )

    def test_without_the_key_the_milestone_is_kept_so_turning_it_on_sends_nothing_old(
        self, workspace: "Workspace", settings: Any
    ) -> None:
        # Turning analytics on later must not count old agents as new.
        agent = _agent(workspace)
        auth = _oauth(workspace)

        record_agent_connected.execute(auth, agent.id)
        settings.AMPLITUDE_API_KEY = "amp_test_key_k209"  # pragma: allowlist secret
        record_agent_connected.execute(auth, agent.id)

        assert _sent() == []
        assert _milestones() == {
            ("agent_connected", agent.id),
            ("workspace_first_agent", workspace.id),
        }

    def test_replay_a_call_that_loses_the_claim_after_the_check_sends_nothing(
        self, workspace: "Workspace", amplitude_on: str
    ) -> None:
        # K263: the race tests below reach this branch only when the threads'
        # timing cooperates. Here, deterministically: a concurrent call
        # records the milestone between this call's check and its claim.
        agent = _agent(workspace)
        auth = _oauth(workspace)

        with connection.execute_wrapper(_milestone_recorded_after_the_check(agent.id)):
            record_agent_connected.execute(auth, agent.id)

        assert _sent() == []
        assert _milestones() == {("agent_connected", agent.id)}


def _milestone_recorded_after_the_check(agent_id: int) -> Callable[..., Any]:
    """An execute_wrapper that runs the first query (the `reached` check) and
    then records the agent's milestone, as a concurrent call that committed
    in between would. Any: the wrapper protocol passes the cursor's own
    execute and its args."""
    checked = False

    def wrapper(execute: Callable[..., Any], sql: str, *args: Any) -> Any:
        nonlocal checked
        result = execute(sql, *args)
        if not checked:
            checked = True
            Milestone.objects.create(kind="agent_connected", subject_id=agent_id)
        return result

    return wrapper


def _connect_in_thread(
    auth: AuthContext, agent_id: int, hold: threading.Event | None = None
) -> tuple[threading.Thread, dict[str, object]]:
    """The use case on its own connection, its transaction held open until
    `hold` is set, so a second call runs while the first has not committed."""
    result: dict[str, object] = {}

    def run() -> None:
        try:
            with transaction.atomic():
                record_agent_connected.execute(auth, agent_id)
                result["done"] = True
                if hold is not None:
                    hold.wait(timeout=10)
        except Exception as exc:  # handed to the test thread, which asserts on it
            result["error"] = exc
        finally:
            connections.close_all()

    thread = threading.Thread(target=run)
    thread.start()
    return thread, result


def _wait_for_done(result: dict[str, object]) -> None:
    deadline = time.monotonic() + 10
    while "done" not in result:
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def _race(auth: AuthContext, first_id: int, second_id: int) -> tuple[object, object, bool]:
    """Two calls at once: the first holds its transaction open while the
    second runs. Returns both results and whether the second had to wait on
    the first's uncommitted milestone."""
    release = threading.Event()
    first_thread, first_result = _connect_in_thread(auth, first_id, hold=release)
    _wait_for_done(first_result)
    second_thread, second_result = _connect_in_thread(auth, second_id)
    second_thread.join(timeout=0.5)
    waited = second_thread.is_alive()
    release.set()
    first_thread.join(timeout=10)
    second_thread.join(timeout=10)
    return first_result, second_result, waited


# transaction=True: each thread commits on its own connection.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_replay_two_agents_connecting_at_once_make_one_first(amplitude_on: str) -> None:
    workspace = BoardFactory.create().workspace
    first, second = _agent(workspace), _agent(workspace)

    # The second blocks on the workspace milestone the first has not committed.
    results = _race(_oauth(workspace), first.id, second.id)

    assert results == ({"done": True}, {"done": True}, True)
    firsts = sorted(p["event_properties"]["is_first_agent_in_workspace"] for p in _sent())
    assert firsts == [False, True]


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_replay_one_agent_connecting_twice_at_once_sends_once(amplitude_on: str) -> None:
    workspace = BoardFactory.create().workspace
    agent = _agent(workspace)

    # Both pass the cheap check before either commits; the claim decides.
    results = _race(_oauth(workspace), agent.id, agent.id)

    assert results == ({"done": True}, {"done": True}, True)
    assert len(_sent()) == 1


def _connect(workspace: "Workspace", agent: "Agent | None" = None) -> None:
    """An agent of `workspace` (a new one unless given) makes its first
    call, with its own token."""
    agent = agent or _agent(workspace)
    record_agent_connected.execute(AuthContext.for_agent_token(workspace.id, 1, agent.id), agent.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestOnboardingEvent:
    """K326.6: the workspace's first agent announces `agent_connected` to
    each person whose sign-up into it was announced, analytics on or off."""

    def test_the_workspaces_first_agent_announces_it(
        self, workspace: "Workspace", settings: Any
    ) -> None:
        onboarding_on(settings)
        owner_id = a_signed_up_owner(workspace.id)

        _connect(workspace)

        assert milestone_events() == [("agent_connected", owner_id, workspace.id)]

    def test_a_second_agent_announces_nothing_more(
        self, workspace: "Workspace", settings: Any
    ) -> None:
        onboarding_on(settings)
        a_signed_up_owner(workspace.id)
        _connect(workspace)

        _connect(workspace)

        assert len(milestone_events()) == 1

    def test_idempotent_agent_connected_onboarding_event(
        self, workspace: "Workspace", settings: Any
    ) -> None:
        onboarding_on(settings)
        a_signed_up_owner(workspace.id)
        agent = _agent(workspace)

        _connect(workspace, agent)
        _connect(workspace, agent)

        assert len(milestone_events()) == 1

    def test_with_the_emitter_off_the_milestone_is_still_claimed(
        self, workspace: "Workspace"
    ) -> None:
        a_signed_up_owner(workspace.id)

        _connect(workspace)

        assert ("workspace_first_agent", workspace.id) in _milestones()
        assert milestone_events() == []
