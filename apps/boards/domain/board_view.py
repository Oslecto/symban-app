"""The board's view in its URL: Hide subtasks (K82), the label filter
(K158.3), the text search (K443) and the card field filter (K276.2). One value for every URL the
board builds, so a route that goes back to the board cannot carry part of
the view (K304): a new view parameter is a new field here, and every URL
built from a BoardView carries it."""

from dataclasses import dataclass
from urllib.parse import urlencode

# K82: the board's "Hide subtasks" view lives in the URL, ?subtasks=hide.
HIDE_SUBTASKS = "hide"

FieldPairs = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class BoardView:
    """`label_ids` and `field_pairs` as a request sent them, or the board's
    canonical ones (its own ids in its order, query_pairs) once checked.
    `q` is the search box's text (K443), already stripped by the form."""

    hide_subtasks: bool = False
    label_ids: tuple[int, ...] = ()
    field_pairs: FieldPairs = ()
    q: str = ""

    def pairs(self) -> list[tuple[str, str]]:
        """The URL parameters: subtasks, labels, the search, then the fields."""
        pairs: list[tuple[str, str]] = []
        if self.hide_subtasks:
            pairs.append(("subtasks", HIDE_SUBTASKS))
        if self.label_ids:
            pairs.append(("labels", ",".join(map(str, self.label_ids))))
        if self.q:
            pairs.append(("q", self.q))
        return pairs + list(self.field_pairs)

    def query(self) -> str:
        """`?` and the parameters, or "" for the plain board."""
        pairs = self.pairs()
        return f"?{urlencode(pairs, safe=',')}" if pairs else ""

    def field_query(self) -> dict[str, list[str]]:
        """The field parameters by name, as list_task_cards reads a URL."""
        query: dict[str, list[str]] = {}
        for name, value in self.field_pairs:
            query.setdefault(name, []).append(value)
        return query
