from typing import Any

import factory

from apps.agents.domain.entities import AgentColor
from apps.agents.models import Agent
from apps.boards.factories import BoardFactory
from apps.boards.models import Board
from apps.workspaces.factories import WorkspaceFactory


def _oldest_board(workspace_id: int) -> Board:
    """The workspace's first board, as create_agent picks it (K57.1), or a
    new one: so agents of one workspace share a board, like in production."""
    board = Board.objects.filter(workspace_id=workspace_id).order_by("created_at", "id").first()
    return board or BoardFactory.create(workspace_id=workspace_id)


class AgentFactory(factory.django.DjangoModelFactory[Agent]):
    class Meta:
        model = Agent

    workspace = factory.SubFactory(WorkspaceFactory)
    board = None
    name = factory.Sequence(lambda n: f"Agent {n}")
    color = AgentColor.ORANGE.value
    # Saving a webhook URL issues the signing secret (set_agent_webhook); a
    # made-up one here keeps factory agents in that shape.
    webhook_secret = factory.Maybe(
        "webhook_url",
        yes_declaration="whsec_" + "f" * 43,  # pragma: allowlist secret
        no_declaration="",
    )

    @classmethod
    def _create(cls, model_class: type[Agent], *args: Any, **kwargs: Any) -> Agent:
        """Keep the agent's board in its workspace (K57): a given `board`
        decides the workspace; otherwise the workspace, from `workspace_id`
        or `workspace`, gives its oldest board. Any: factory_boy's kwargs."""
        board = kwargs.get("board")
        if board is None and kwargs.get("board_id") is not None:
            board = kwargs["board"] = Board.objects.get(pk=kwargs.pop("board_id"))
        if board is not None:
            kwargs["workspace_id"] = board.workspace_id
        workspace_id = kwargs.get("workspace_id") or kwargs["workspace"].pk
        kwargs.pop("workspace", None)  # the id wins over the SubFactory's workspace
        kwargs["workspace_id"] = workspace_id
        if board is None:
            kwargs["board"] = _oldest_board(workspace_id)
        return super()._create(model_class, *args, **kwargs)
