"""The credential of the MCP call being served, for the audit trail (K31.1).

The MCP view binds it around one call; activity_gateway.record reads it to
stamp the entries an agent writes with the credential used (see
credential_provenance). It only annotates: no rule reads it to decide
anything. A context variable instead of a parameter because every write
tool and its use case would otherwise thread it through, a rewrite K31.2
(`as_agent` on every write) does anyway; it may then carry it on the actor.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from apps.agents.domain.credentials import AuthContext

_current: ContextVar[AuthContext | None] = ContextVar("mcp_credential", default=None)


@contextmanager
def bound(auth: AuthContext) -> Iterator[None]:
    """`auth` is the current credential inside the block, and only there."""
    reset_token = _current.set(auth)
    try:
        yield
    finally:
        _current.reset(reset_token)


def current() -> AuthContext | None:
    """The credential of the MCP call being served; None outside one."""
    return _current.get()
