from apps.agents.usecases import list_agents
from apps.tasks.domain.cards import CardAssignee, agent_assignee, person_assignee
from apps.tasks.domain.statuses import AgentStatus
from apps.workspaces.usecases import list_members
from core.user_action import user_action


@user_action("list_people", "list_agents")
def execute(workspace_id: int, board_id: int) -> list[CardAssignee]:
    """Who a mention on a task of the board can name (K115.6): the
    workspace's people who open the board (K412), then the board's active
    agents, each by name with its avatar. The same rule add_comment and update_task check
    (_mentions._can_mention). Raises BoardNotFound for a board of another
    workspace. Read-only, so it takes no actor.

    Feeds the task modal's @ autocomplete; MCP agents pick from
    list_people/list_agents.
    """
    people = [
        person_assignee(m.person, m.image_id)
        for m in list_members.execute(workspace_id, board_id=board_id)
    ]
    agents = [
        agent_assignee(agent.pk, agent.name, agent.color, AgentStatus.NONE, image_id=agent.image_id)
        for agent in list_agents.execute(workspace_id, board_id, within=None)
    ]
    return people + agents
