from apps.dispatches.domain.statuses import BOARD_ARCHIVED
from apps.dispatches.gateways import delivery_gateway


def execute(board_id: int) -> int:
    """Close the board's pending deliveries as failed, "board archived"
    (K157.3): an archived board sends nothing, not even what was queued.
    Returns how many were closed. Called when the board is archived
    (K157.5), in that transaction.

    Idempotent: a closed delivery is no longer pending, so a second run
    closes none. A delivery queued for a retry keeps its job; the job finds
    it failed and sends nothing.
    """
    return delivery_gateway.fail_pending_of_board(board_id, BOARD_ARCHIVED)
