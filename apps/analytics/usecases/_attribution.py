"""Who an agent's event counts under (K261, the owner's option C1 on request
256): the person behind its MCP credential (an OAuth connection, a workspace
token), else, for an agent token, the workspace's oldest owner. Every
person then counts once, whatever connects their agents; the event still
says actor_kind=agent and agent_id."""

from apps.workspaces.gateways import membership_gateway


def person_for_agent(credential_person_id: int | None, workspace_id: int) -> int | None:
    """None only for a workspace with no owner left: the agent then stands
    in as a device (domain.card_writes, domain.agent_connections)."""
    if credential_person_id is not None:
        return credential_person_id
    return membership_gateway.oldest_owner_id(workspace_id)


def person_for_integration(workspace_id: int) -> int | None:
    """None only for a workspace with no owner left: the integration then
    stands in as a device (domain.card_writes)."""
    return membership_gateway.oldest_owner_id(workspace_id)
