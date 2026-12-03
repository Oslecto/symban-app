from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentArchived
from apps.agents.gateways import agent_gateway, event_gateway
from apps.agents.usecases import check_acting_board
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.gateways import column_gateway
from apps.integrations.domain.edits import (
    IntegrationEdit,
    IntegrationSettings,
    apply_edit,
    check_closing_column,
    check_edit_fits,
    integration_changes,
)
from apps.integrations.domain.entities import Preset
from apps.integrations.domain.exceptions import AssigneeOnAnotherBoard
from apps.integrations.domain.rules import check_action_path_fits, check_rules_fit, move_columns
from apps.integrations.gateways import integration_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.events import AgentEvent
    from apps.integrations.models import Integration


@dataclass(frozen=True)
class UpdatedIntegration:
    """The integration after an edit and the fields the edit changed;
    empty when it changed nothing."""

    integration: "Integration"
    changed: tuple[str, ...]


@user_action("update_integration")
def execute(
    workspace_id: int,
    integration_id: int,
    edit: IntegrationEdit,
    event: "AgentEvent | None" = None,
    *,
    actor: Actor,
) -> UpdatedIntegration:
    """Edit an integration's name, destination column, mapping, assignee,
    what a delivery does when its group's task is done, its action rules or
    the column `close` moves tasks to (K134.4), or a public form's form
    (K135: its templates are fixed and it assigns nobody). The board, the preset and
    the secret never change here (the secret is UI-only).

    The columns (move rules' too, K326.4) must be on the integration's
    board; rules only fit deliveries that carry an action (the preset's, or
    generic JSON's event field, `action_path`, which only generic JSON has);
    a move rule needs Group by, checked on the settings as they will be;
    and the assignee an
    active agent of it, as assign_task requires of an assignee. A person may
    edit any integration of the workspace; an agent only those of its board.

    Mirror state: values the integration already has change nothing. It
    changes no task, so it writes no timeline entry (#100).

    `event` (MCP) is claimed before the change, in the same transaction; a
    replay answers with the first call's result and changes nothing.

    Raises IntegrationNotFound (also another workspace's),
    ActingAgentOnAnotherBoard, ColumnNotFound, InvalidActionRules,
    InvalidActionPath,
    ClosingColumnIsDestination (closing into the destination column),
    NotAForm, FormMappingIsFixed, InvalidForm,
    AgentNotFound, AgentArchived, AssigneeOnAnotherBoard or
    IntegrationNameAlreadyTaken.
    """
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "update_integration"):
            first = event_gateway.get_result(event)
            return UpdatedIntegration(
                integration_gateway.get_integration(workspace_id, first["integration_id"]),
                tuple(first["changed"]),
            )
        integration = integration_gateway.lock_integration(workspace_id, integration_id)
        check_acting_board.execute(actor, integration.board_id)
        _check_column(workspace_id, integration.board_id, edit.column_id)
        if edit.close_column is not None:
            _check_column(workspace_id, integration.board_id, edit.close_column.column_id)
        if edit.action_rules is not None:
            for column_id in move_columns(edit.action_rules):
                _check_column(workspace_id, integration.board_id, column_id)
        if edit.assignee is not None and edit.assignee.agent_id is not None:
            _check_assignee(workspace_id, integration.board_id, edit.assignee.agent_id)
        current = integration_gateway.settings_of(integration)
        check_edit_fits(edit, current)
        changed = integration_changes(edit, current)
        if changed:
            updated = check_closing_column(apply_edit(edit, current))
            _check_rules(Preset(integration.preset), updated)
            integration_gateway.update_integration(integration_id, updated)
        if event is not None:
            event_gateway.save_result(
                event, {"integration_id": integration_id, "changed": list(changed)}
            )
        return UpdatedIntegration(
            integration_gateway.get_integration(workspace_id, integration_id), changed
        )


def _check_rules(preset: Preset, settings: IntegrationSettings) -> None:
    """On the settings as they will be, so clearing Group by or the event
    field under rules that need them is refused too (K326.4)."""
    check_action_path_fits(preset, settings.action_path)
    check_rules_fit(
        preset,
        settings.action_rules,
        action_path=settings.action_path,
        group_by=settings.mapping.group_by_template,
    )


def _check_column(workspace_id: int, board_id: int, column_id: int | None) -> None:
    if column_id is None:
        return
    column = column_gateway.find_column(workspace_id, column_id)
    if column is None or column.board_id != board_id:
        raise ColumnNotFound()


def _check_assignee(workspace_id: int, board_id: int, agent_id: int) -> None:
    agent = agent_gateway.get_agent(workspace_id, agent_id)
    if agent.board_id != board_id:
        raise AssigneeOnAnotherBoard()
    if agent.archived_at is not None:
        raise AgentArchived(agent_id)
