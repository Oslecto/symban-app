"""Who an action wakes up (#27)."""

from apps.agents.domain.actors import Actor


def agents_to_trigger(actor: Actor, agent_ids: list[int]) -> list[int]:
    """The agents to dispatch to, once each, in order. An agent is never
    triggered by its own action: that would loop (an agent moving its task
    into a trigger column would wake itself up again)."""
    triggered: list[int] = []
    for agent_id in agent_ids:
        is_self = actor.is_agent and actor.id == agent_id
        if not is_self and agent_id not in triggered:
            triggered.append(agent_id)
    return triggered


def manager_is_actor(actor: Actor, manager_agent_id: int) -> bool:
    """Whether the workspace manager did it: then telling the manager would
    only echo its own action back, and it is skipped."""
    return actor.is_agent and actor.id == manager_agent_id
