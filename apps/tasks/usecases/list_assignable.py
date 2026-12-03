from apps.agents.usecases import list_agents
from apps.tasks.domain.cards import CardAssignee, agent_assignee, person_assignee, unassigned
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.gateways import task_gateway
from apps.tasks.usecases import get_task_card
from apps.workspaces.usecases import list_members
from core.user_action import user_action


@user_action("list_people", "list_agents")
def execute(workspace_id: int, task_id: int) -> list[CardAssignee]:
    """Who can still be assigned to the task: the workspace's people who
    open the task's board (K412: assign_task refuses the others), then the
    agents of the task's board (K57.3: assign_task refuses the others),
    each by name, minus those already on it. Raises TaskNotFound for a task
    outside the workspace. Read-only, so it takes no actor.

    Feeds the UI picker; MCP agents pick from list_people/list_agents.
    """
    card = get_task_card.execute(workspace_id, task_id)
    board_id = task_gateway.find_board_id(workspace_id, task_id)
    people = [
        person_assignee(member.person)
        for member in list_members.execute(workspace_id, board_id=board_id)
    ]
    agents = [
        agent_assignee(agent.pk, agent.name, agent.color, AgentStatus.NONE)
        for agent in list_agents.execute(workspace_id, board_id, within=None)
    ]
    return unassigned(people + agents, card)
