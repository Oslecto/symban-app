from dataclasses import replace
from datetime import datetime

from django.utils import timezone

from apps.agents.gateways import workspace_token_gateway
from apps.boards.domain.access import BoardVisibility, Viewer
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.gateways import board_gateway, column_gateway
from apps.tasks.domain.column_times import ColumnEvent
from apps.tasks.domain.work_reports import (
    DEFAULT_REPORT_DAYS,
    ReportBoard,
    WorkReport,
    build_report,
    credential_ids,
    delivered_task_ids,
    edge_column_ids,
    period,
)
from apps.tasks.gateways import activity_gateway, approval_gateway, task_gateway
from apps.tasks.usecases._reports import report_scope
from apps.workspaces.domain.people import display_name
from apps.workspaces.gateways import person_gateway
from core.user_action import user_action


@user_action("get_work_report")
def execute(
    viewer: Viewer,
    days: int = DEFAULT_REPORT_DAYS,
    board_id: int | None = None,
    *,
    with_stages: bool = True,
) -> WorkReport:
    """The work report (K400, domain/work_reports.py) of the boards the
    viewer reports on, or of one of them (`board_id`), over the last `days`
    São Paulo days. Read-only, so it takes no actor. A constant number of
    queries, whatever the number of boards, cards and entries.

    A workspace Owner reports on every board of the workspace not
    archived, with everyone's rows; anyone else on the boards they open,
    with their own row in `contributors`, and a team leader everyone's
    rows on the boards of the teams they lead (K410, K415;
    _reports.report_scope). An agent token, a
    credential with no person behind it and someone who left the workspace
    get ReportsNotAllowed. A `board_id` outside that scope raises
    BoardNotFound, as one that does not exist. InvalidReportPeriod for
    `days` other than 7, 30 or 90.

    `with_stages=False` leaves out the time in each column (K407) and its
    two reads: the Reports page's views that do not show it skip that cost
    (K407.1 review, comment 22888).
    """
    span = period(days, timezone.now())
    scope, kind, rows = report_scope(viewer)
    if board_id is not None:
        scope &= {board_id}
    boards = _report_boards(viewer.workspace_id, scope)
    if board_id is not None and not boards:
        raise BoardNotFound.in_workspace(board_id)
    ids = [board.id for board in boards]
    entries = activity_gateway.report_entries_since(ids, span.start)
    delivered = delivered_task_ids(span, entries, boards)
    entries += activity_gateway.report_entries_before(delivered, span.start)
    credentials = workspace_token_gateway.list_in_workspace(
        viewer.workspace_id, credential_ids(entries)
    )
    credential_people = {
        row.pk: row.created_by_id for row in credentials if row.created_by_id is not None
    }
    person_ids = {entry.person_id for entry in entries if entry.person_id is not None}
    people = person_gateway.list_people(person_ids | set(credential_people.values()))
    report = build_report(
        span,
        boards,
        entries,
        credential_people=credential_people,
        people={p.pk: display_name(p.first_name, p.last_name, p.username) for p in people},
        in_progress=task_gateway.in_progress(ids, edge_column_ids(boards)),
        waiting=approval_gateway.open_counts_by_board(ids),
        column_events=_column_events(ids, span.start) if with_stages else None,
        by_person=rows,
    )
    return replace(report, scope=kind)


def _column_events(board_ids: list[int], start: datetime) -> list[ColumnEvent]:
    """K407: where each card stood when the period began, then its moves."""
    before = activity_gateway.last_column_events_before(board_ids, start)
    return before + activity_gateway.column_events_since(board_ids, start)


def _report_boards(workspace_id: int, scope: set[int]) -> list[ReportBoard]:
    """The boards of the scope not archived, by name, with their first and
    last columns. Two queries."""
    boards = board_gateway.list_boards(workspace_id, within=scope)
    columns: dict[int, list[tuple[int, str]]] = {}
    for column in column_gateway.list_for_boards([board.pk for board in boards]):
        columns.setdefault(column.board_id, []).append((column.pk, column.name))
    return [
        ReportBoard(
            id=board.pk,
            name=board.name,
            private=board.visibility == BoardVisibility.PRIVATE.value,
            first_column_id=columns[board.pk][0][0],
            done_column_id=columns[board.pk][-1][0],
            done_column_name=columns[board.pk][-1][1],
            columns=tuple(columns[board.pk]),
        )
        for board in boards
    ]
