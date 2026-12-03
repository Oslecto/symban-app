from apps.boards.gateways import live_gateway
from apps.tasks.gateways import task_gateway


def workspace_changed(workspace_id: int) -> None:
    """Tell the workspace's open boards, on commit (K38). Call it inside
    the use case's transaction, only when something changed, so a replay
    signals nothing."""
    live_gateway.workspace_changed(workspace_id)


def task_changed(task_id: int) -> None:
    """Tell the open boards of the task's workspace, on commit (K38). Call
    it inside the use case's transaction, only when the task changed, so a
    replay signals nothing."""
    task = task_gateway.find_with_board(task_id)
    assert task is not None  # Just changed, in this transaction.
    live_gateway.workspace_changed(task.column.board.workspace_id)
