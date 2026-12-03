from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.entities import AgentColor, AgentData
from apps.agents.usecases import create_agent, generate_agent_token, list_agents
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_boards
from apps.workspaces.domain.entities import DemoSeed
from apps.workspaces.domain.people import build_person
from apps.workspaces.gateways import person_gateway
from apps.workspaces.usecases import get_current_workspace

if TYPE_CHECKING:
    from apps.agents.models import Agent
    from apps.boards.models import Board

DEMO_USERNAME = "demo"
DEMO_EMAIL = "demo@example.com"
DEMO_BOARD = "Demo"
DEMO_AGENT = "Demo agent"


def execute(password: str) -> DemoSeed:
    """A local demo: one person, their workspace, a Dev board and an agent
    with a working MCP token. Dev-only (the seed_demo command refuses to run
    without DEBUG), like createsuperuser, so it has no MCP tool.

    Safe to repeat: the person, board and agent are found by name before
    being created (ignoring case, like their uniqueness rule), so N runs
    leave one of each. The token is the exception
    by design: only its hash is stored, so every run issues a new one (and
    revokes the previous) to be able to print it.
    """
    with transaction.atomic():
        user = person_gateway.upsert_person(DEMO_USERNAME, DEMO_EMAIL, password)
        person = build_person(user.pk, user.first_name, user.last_name, user.get_username())
        workspace_id = get_current_workspace.execute(person).pk
        board = _demo_board(workspace_id)
        agent = _demo_agent(workspace_id)
        token = generate_agent_token.execute(workspace_id, agent.pk)
    return DemoSeed(email=DEMO_EMAIL, board_id=board.id, agent_name=agent.name, token=token)


def _demo_board(workspace_id: int) -> "Board":
    for board in list_boards.execute(workspace_id, DEMO_BOARD, within=None):
        if board.name.casefold() == DEMO_BOARD.casefold():
            return board
    return create_board.execute(workspace_id, BoardData(name=DEMO_BOARD, template="dev"))


def _demo_agent(workspace_id: int) -> "Agent":
    for agent in list_agents.execute(workspace_id, within=None):
        if agent.name.casefold() == DEMO_AGENT.casefold():
            return agent
    return create_agent.execute(workspace_id, AgentData(name=DEMO_AGENT, color=AgentColor.VIOLET))
