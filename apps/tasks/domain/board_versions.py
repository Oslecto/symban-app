"""What changed on a board since someone last looked (K38).

The board page asks for its version while open and re-renders only when it
differs; an agent can do the same through MCP. The version is derived from
rows that already change with every visible change, so no write path has to
remember to bump a counter.
"""

from dataclasses import dataclass
from hashlib import sha256

# Short enough for a header and a query string, long enough that two
# different boards never share one by chance.
VERSION_LENGTH = 16


@dataclass(frozen=True)
class BoardVersion:
    """`version` changes whenever anything the board shows changes.
    `cursor` is the newest timeline entry of the board's tasks (0 with
    none): pass it back as `since` to count what happened after it.
    `changes` is how many entries came after `since` by someone other than
    the caller (0 without `since`). `attention_version` changes only when
    someone other than an agent, a person or an integration, writes on the
    timeline of the board's tasks (K291): an agent's entries leave it as
    it is."""

    version: str
    cursor: int
    changes: int
    attention_version: str


def fingerprint(*parts: object) -> str:
    """A short stable hash of `parts` (ints, strings and tuples of them,
    whose repr is deterministic)."""
    return sha256(repr(parts).encode()).hexdigest()[:VERSION_LENGTH]


@dataclass(frozen=True)
class TimelineSummary:
    """The timeline of a board's tasks, in counts and newest ids: all of
    it, and the entries by a person or an integration alone (K291). Counts as well as ids,
    because ids are assigned before commit: an entry committed late can
    have a lower id than one already seen (K38)."""

    entries: int
    newest: int
    attention_entries: int
    attention_newest: int
