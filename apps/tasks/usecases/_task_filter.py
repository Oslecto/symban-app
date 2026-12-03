from apps.agents.gateways import agent_gateway
from apps.tasks.domain.exceptions import AgentNotOnBoard, PersonNotInWorkspace
from apps.tasks.domain.filters import TaskFilter
from apps.workspaces.gateways import membership_gateway


def check_task_filter(workspace_id: int, board_id: int, task_filter: TaskFilter) -> None:
    """The filter's agent must be of the board (K176) and its person of the
    workspace (K203.4): an empty list would read as "nothing assigned to
    them". Raises AgentNotOnBoard or PersonNotInWorkspace."""
    agent_id = task_filter.assignee_agent_id
    if agent_id is not None and not agent_gateway.is_on_board(board_id, agent_id):
        raise AgentNotOnBoard(agent_id, board_id)
    person_id = task_filter.assignee_person_id
    if person_id is not None and not membership_gateway.is_member(workspace_id, person_id):
        raise PersonNotInWorkspace(person_id)
