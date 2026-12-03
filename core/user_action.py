"""The marker behind the MCP parity gate (ADR-001, #28).

A use case that a person reaches from the UI is a *user action*. Its
`execute` carries `@user_action(...)`, naming the MCP tools that give agents
the same capability. `apps/mcp/test_parity.py` checks the names against the
tool registry, so CI fails when a user action has no tool.

This module imports nothing from `apps`, so any use case may import it
without creating a cycle.
"""

from collections.abc import Callable
from dataclasses import dataclass

_ATTRIBUTE = "__user_action__"


@dataclass(frozen=True)
class UserAction:
    """What the parity gate reads: the tools that cover a use case, or
    that it is UI-only (an ADR-001 exception)."""

    mcp_tools: tuple[str, ...]
    ui_only: bool


def user_action[F: Callable[..., object]](
    *mcp_tools: str, ui_only: bool = False
) -> Callable[[F], F]:
    """Mark a use case's `execute` as a user action.

    `@user_action("approve", "reply")`: these MCP tools cover it.
    `@user_action(ui_only=True)`: no tool on purpose; only ADR-001
    Exceptions may say so (the gate holds the list).
    `@user_action()`: a parity gap. The gate fails unless the gap is in
    its ledger of open decisions.

    The function is returned unchanged; only the mark is added.
    """
    if ui_only and mcp_tools:
        raise ValueError("A UI-only use case cannot name an MCP tool.")
    action = UserAction(mcp_tools=mcp_tools, ui_only=ui_only)

    def mark(execute: F) -> F:
        setattr(execute, _ATTRIBUTE, action)
        return execute

    return mark


def user_action_of(execute: Callable[..., object]) -> UserAction | None:
    """The mark on a use case's `execute`, or None when it has none."""
    action = getattr(execute, _ATTRIBUTE, None)
    return action if isinstance(action, UserAction) else None
