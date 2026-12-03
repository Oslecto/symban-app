from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import McpSession
from apps.mcp.tools.base import JSONObject, SessionTool
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.column_times import Stage
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.domain.work_reports import (
    DEFAULT_REPORT_DAYS,
    REPORT_DAYS,
    REPORT_TIMEZONE,
    BoardReport,
    ContributorReport,
    DayCount,
)
from apps.tasks.usecases import get_work_report


def _days(counts: tuple[DayCount, ...]) -> list[JSONObject]:
    return [{"date": day.date.isoformat(), "count": day.count} for day in counts]


def stage_json(stage: Stage) -> JSONObject:
    """K407: a column's time. The board's last column has no numbers (None)."""
    stats, now = stage.stats, stage.now
    oldest = now.oldest
    return {
        "column": {"id": stage.column_id, "name": stage.column_name},
        "passages": None if stats is None else stats.passages,
        "median_seconds": None if stats is None else stats.median_seconds,
        "p90_seconds": None if stats is None else stats.p90_seconds,
        "mean_seconds": None if stats is None else stats.mean_seconds,
        "now": {
            "count": now.count,
            "median_age_seconds": now.median_age_seconds,
            "oldest": None
            if oldest is None
            else {"task_id": oldest.task_id, "key": oldest.key, "age_seconds": oldest.age_seconds},
            "over_p90": now.over_p90,
        },
    }


def _board_json(board: BoardReport) -> JSONObject:
    return {
        "id": board.id,
        "name": board.name,
        "private": board.private,
        "done_column": {"id": board.done_column_id, "name": board.done_column_name},
        "delivered": board.delivered,
        "created": board.created,
        "worked": board.worked,
        "in_progress_now": board.in_progress_now,
        "in_progress_quiet": board.in_progress_quiet,
        "waiting_now": board.waiting_now,
        "delivered_by_day": _days(board.delivered_by_day),
        "worked_by_day": _days(board.worked_by_day),
        "stages": [stage_json(stage) for stage in board.stages],
        "bottleneck_column_id": board.bottleneck_column_id,
    }


def _contributor_json(person: ContributorReport) -> JSONObject:
    return {
        "kind": person.kind.value,
        "id": person.id,
        "name": person.name,
        "delivered": person.delivered,
        "worked": person.worked,
        "delivered_by_day": _days(person.delivered_by_day),
        "worked_by_day": _days(person.worked_by_day),
        "boards": [
            {"id": b.id, "name": b.name, "delivered": b.delivered, "worked": b.worked}
            for b in person.boards
        ],
    }


def _get_work_report(session: McpSession, arguments: JSONObject) -> JSONObject:
    # ReportsNotAllowed is a TaskError: a rule, not a failure, so not transient.
    with domain_errors_as_tool_errors((BoardError, TaskError)):
        report = get_work_report.execute(
            session.auth.viewer,
            arguments.get("days", DEFAULT_REPORT_DAYS),
            arguments.get("board_id"),
        )
    totals = report.totals
    return {
        "period": {
            "from": report.period.start.isoformat(),
            "to": report.period.end.astimezone(REPORT_TIMEZONE).isoformat(),
            "days": report.period.days,
            "timezone": str(REPORT_TIMEZONE),
        },
        # ReportScope: every board (an Owner) or the boards the person opens,
        # with everyone's rows on the teams they lead ("teams", K415) or only
        # their own ("member", K410).
        "scope": report.scope.value,
        "totals": {
            "delivered": totals.delivered,
            "created": totals.created,
            "worked": totals.worked,
            "in_progress_now": totals.in_progress_now,
            "in_progress_quiet": totals.in_progress_quiet,
            "waiting_now": totals.waiting_now,
        },
        "boards": [_board_json(board) for board in report.boards],
        "contributors": [_contributor_json(person) for person in report.contributors],
    }


TOOL = SessionTool(
    name="get_work_report",
    description=(
        "Cards delivered, created, worked, in progress and waiting, per board and per person "
        "(a member: only self), by day; time per column and bottleneck per board; last 7, 30 or 90 days "
        "(default 7)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "days": {"type": "integer", "enum": list(REPORT_DAYS)},
            "board_id": {"type": "integer", "minimum": 1, "description": "Only this board."},
        },
        "additionalProperties": False,
    },
    handler=_get_work_report,
)
