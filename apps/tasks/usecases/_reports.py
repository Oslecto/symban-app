"""Shared by the work report use cases (K400): who reports, on which boards."""

from apps.boards.domain.access import Viewer
from apps.boards.gateways import board_access_gateway
from apps.tasks.domain.exceptions import ReportsNotAllowed
from apps.tasks.domain.work_reports import EVERYONE, ReportScope, Rows, scope_for
from apps.workspaces.domain.entities import Role
from apps.workspaces.gateways import membership_gateway


def report_scope(viewer: Viewer) -> tuple[set[int], ReportScope, Rows]:
    """The boards the viewer reports on, archived ones included, the
    scope (ReportScope) and whose actions "By person" counts where (Rows).
    The boards are the ones the access filter opens to the viewer, never a
    filter of its own: every board for an Owner, with everyone's rows; the
    boards they open for anyone else (K410, K415), with only their own row,
    but for a team leader everyone's rows on the boards of the teams they
    lead (the filter's leader clause alone, K400.3; those boards are among
    the ones they open).

    ReportsNotAllowed with no person behind the viewer (an agent token, a
    credential with no person) or a person no longer in the workspace."""
    person_id = viewer.person_id
    if viewer.agent_id is not None or person_id is None:
        raise ReportsNotAllowed()
    facts = membership_gateway.role_and_leadership(person_id, viewer.workspace_id)
    if facts is None:
        raise ReportsNotAllowed()
    scope = scope_for(is_owner=facts[0] is Role.OWNER, leads_a_team=facts[1])
    boards = board_access_gateway.accessible_board_ids(viewer.workspace_id, person_id)
    if scope is ReportScope.WORKSPACE:
        return boards, scope, EVERYONE
    led = (
        board_access_gateway.led_board_ids(viewer.workspace_id, person_id)
        if scope is ReportScope.TEAMS
        else set()
    )
    return boards, scope, Rows(reader=person_id, everyone_on=frozenset(led))
