"""K209: agent_connected, once per agent, on the first MCP call that names
it (an agent token, a write's as_agent, whoami's agent_id). The MCP server
calls it on every such call, so the common case (the agent connected long
ago) costs one indexed lookup and nothing else."""

from django.db import transaction
from django.utils.timezone import now

from apps.agents.domain.credentials import AuthContext, CredentialKind
from apps.agents.gateways import agent_gateway, workspace_token_gateway
from apps.analytics.domain.agent_connections import AgentConnection, agent_connected_event
from apps.analytics.domain.milestones import MilestoneKind
from apps.analytics.gateways import amplitude_gateway, milestone_gateway, outbox_gateway
from apps.analytics.usecases._attribution import person_for_agent
from apps.boards.gateways import board_gateway
from apps.lifecycle.domain.onboarding import OnboardingKind
from apps.lifecycle.usecases import record_milestone_event
from apps.workspaces.gateways import membership_gateway


def execute(auth: AuthContext, agent_id: int) -> None:
    """`agent_id` is an agent of `auth`'s workspace, already resolved by the
    caller. The milestones are claimed with analytics off too: turning the
    key on later must not count every old agent as new.

    Once, under replays and races: the agent's milestone is claimed first
    and only its winner goes on; the workspace's milestone, claimed next in
    the same transaction, decides is_first_agent_in_workspace (a concurrent
    claim waits on the unique index and loses). The workspace's winner
    also announces it to the onboarding integration (K326.6), in the same
    transaction.
    """
    if milestone_gateway.reached(MilestoneKind.AGENT_CONNECTED, agent_id):
        return
    with transaction.atomic():
        if not milestone_gateway.claim(MilestoneKind.AGENT_CONNECTED, agent_id):
            return
        first = milestone_gateway.claim(MilestoneKind.WORKSPACE_FIRST_AGENT, auth.workspace_id)
        if first:
            record_milestone_event.execute(auth.workspace_id, OnboardingKind.AGENT_CONNECTED, now())
        if amplitude_gateway.is_configured():
            outbox_gateway.record(agent_connected_event(_connection(auth, agent_id, first), now()))


def _connection(auth: AuthContext, agent_id: int, first: bool) -> AgentConnection:
    """What the event says, the names (K261) as they are now: the outbox
    row keeps them, whenever it is sent."""
    workspace_id = auth.workspace_id
    agent = agent_gateway.get_agent(workspace_id, agent_id)
    oauth = auth.credential_kind is CredentialKind.OAUTH
    return AgentConnection(
        workspace_id=workspace_id,
        agent_id=agent_id,
        board_id=agent.board_id,
        oauth=oauth,
        person_id=person_for_agent(auth.person_id, workspace_id),
        client_name=workspace_token_gateway.label_of(auth.credential_id) if oauth else "",
        first_in_workspace=first,
        workspace_name=membership_gateway.workspace_name(workspace_id),
        board_name=board_gateway.get_board(workspace_id, agent.board_id).name,
        agent_name=agent.name,
    )
