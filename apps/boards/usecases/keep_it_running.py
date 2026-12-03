from apps.agents.gateways import agent_gateway
from apps.boards.domain.onboarding import (
    BoardAgent,
    KeepItRunning,
    keep_it_running_request,
    with_instructions,
)
from apps.boards.gateways import board_gateway
from apps.playbooks.domain.entities import Document, Revision, Subject
from apps.playbooks.gateways import revision_gateway
from core.user_action import user_action


@user_action("get_playbook", "get_onboarding_guide", "list_agents")
def execute(workspace_id: int, board_id: int, *, person_id: int | None = None) -> KeepItRunning:
    """What a person sends their AI so it schedules the board's routine
    (K148.3, the board menu's "Keep it running"): the generated request
    plus the board's own instruction (K438) and, for `person_id`, that
    person's own (K438.2). Read-only, so it takes no actor. An agent gets
    the same text from get_playbook(keep_running), and the guide's step
    from get_onboarding_guide.

    Raises BoardNotFound for a board of another workspace.
    """
    board = board_gateway.get_board(workspace_id, board_id)
    agents = agent_gateway.list_agents(workspace_id, board.pk)
    default = keep_it_running_request(
        board.name, board.pk, [BoardAgent(agent.pk, agent.name) for agent in agents]
    )
    instruction = revision_gateway.latest(
        Subject(workspace_id, board.pk, document=Document.KEEP_RUNNING)
    )
    mine = None
    if person_id is not None:
        mine = revision_gateway.latest(
            Subject(workspace_id, board.pk, document=Document.KEEP_RUNNING, person_id=person_id)
        )
    text = with_instructions(default, _content(instruction), _content(mine))
    return KeepItRunning(text, default, instruction, mine)


def _content(revision: Revision | None) -> str:
    return "" if revision is None else revision.content
