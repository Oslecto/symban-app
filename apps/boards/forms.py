from django import forms
from django.contrib.postgres.forms import SimpleArrayField
from django.http import HttpRequest

from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.board_rows import BoardFilter
from apps.boards.domain.board_view import HIDE_SUBTASKS, BoardView
from apps.boards.domain.process_models import PROCESS_MODELS
from apps.tasks.domain.field_filter_query import requested_pairs
from apps.tasks.domain.search import MAX_QUERY_LENGTH
from apps.tasks.domain.tags import parse_label_ids
from core.ids import parse_positive_id


class BoardSearchForm(forms.Form):
    """The board switcher's search box. CharField strips surrounding spaces;
    the length cap matches Board.name, so a longer query cannot match."""

    q = forms.CharField(required=False, max_length=80)


class ColumnTriggerForm(forms.Form):
    """The trigger toggle in a column header. Posts the value the column
    should end with ("true"/"false"), not "flip it", so a double submit
    lands in the same state."""

    is_trigger = forms.TypedChoiceField(
        choices=[("true", "true"), ("false", "false")], coerce=lambda value: value == "true"
    )


class BoardForm(forms.Form):
    """The "New board" form and the name on "Board settings". Accepts anything: the name
    rules live in normalize_board_name and the template keys in
    board_template, so the UI and the MCP tools reject the same input with
    the same message."""

    name = forms.CharField(required=False, strip=False)
    template = forms.CharField(required=False)
    # K68: "New board" only; blank means the first letter of the name.
    key_prefix = forms.CharField(required=False, strip=False)
    # K395.6: "New board" only; anything but "private" or "team" is the
    # workspace.
    visibility = forms.CharField(required=False)
    # K398.5: "New board" only; the board's team id, blank for none.
    team = forms.CharField(required=False)


class WelcomeBoardForm(forms.Form):
    """The onboarding's "Make a board myself" (K189.1): a name and the kind
    of work, whose process model gives the board's template. The name is
    checked by create_board, as on "New board"."""

    name = forms.CharField(required=False, strip=False)
    area = forms.ChoiceField(
        choices=[(model.key, model.name) for model in PROCESS_MODELS],
        error_messages={
            "required": "Pick the kind of work.",
            "invalid_choice": "Pick the kind of work.",
        },
    )


class ColumnNameForm(forms.Form):
    """'+ Column' and the column menu's rename. Accepts anything: the name
    rules live in normalize_column_name."""

    name = forms.CharField(required=False, strip=False)


class RemoveColumnForm(forms.Form):
    """The column menu's remove: where its tasks go, when it has any."""

    target_column_id = forms.IntegerField(required=False, min_value=1)


class ColumnOrderForm(forms.Form):
    """A whole board order, "3,1,2", from the move buttons and the column
    drag; reorder_columns checks it names every column once."""

    column_ids = SimpleArrayField(forms.IntegerField(min_value=1))


class BoardViewForm(forms.Form):
    """The board's view options in its URL (K82). Any other value of
    `subtasks` is no filter: an old bookmark still opens the board."""

    subtasks = forms.ChoiceField(choices=[(HIDE_SUBTASKS, HIDE_SUBTASKS)], required=False)

    def hides_subtasks(self) -> bool:
        return self.is_valid() and self.cleaned_data["subtasks"] == HIDE_SUBTASKS


class BoardTextSearchForm(forms.Form):
    """The board's search box (K443). CharField strips surrounding spaces;
    a query past the box's own cap is no search, not a 400."""

    q = forms.CharField(required=False, max_length=MAX_QUERY_LENGTH)

    def text(self) -> str:
        return self.cleaned_data["q"] if self.is_valid() else ""


def parse_board_view(request: HttpRequest) -> BoardView:
    """The board's view as this request's URL sends it, the only reader of
    it (K304): the board page and every route back to it use this, so none
    can drop a view parameter. Labels and fields are as sent, unchecked
    against the board; the board page canonicalizes them."""
    query = request.GET
    return BoardView(
        hide_subtasks=BoardViewForm(query).hides_subtasks(),
        label_ids=parse_label_ids(query.getlist("labels")),
        field_pairs=tuple(requested_pairs({name: query.getlist(name) for name in query})),
        q=BoardTextSearchForm(query).text(),
    )


class BoardLiveForm(forms.Form):
    """The open board's poll (K38): the version it shows and two timeline
    cursors, `since` its last announcement (K39) and `seen` its last look
    (K40). All optional: the first poll has none. The caps keep a made-up
    number out of the database's range."""

    v = forms.CharField(required=False, max_length=64)
    since = forms.IntegerField(required=False, min_value=0, max_value=2**63 - 1)
    seen = forms.IntegerField(required=False, min_value=0, max_value=2**63 - 1)


class CardFieldForm(forms.Form):
    """Board settings' "Add field" (K257.1). Accepts any name and type: the
    rules live in apps/boards/domain/card_fields.py, so the page and the MCP
    update_board refuse the same input with the same message. The options
    box is one comma-separated line, read only for a select.
    `drop_old_values` is the confirmation of a removed field brought back
    as another type (K444)."""

    name = forms.CharField(required=False, strip=False)
    type = forms.CharField(required=False)
    options = forms.CharField(required=False)
    drop_old_values = forms.BooleanField(required=False)

    def clean_options(self) -> tuple[str, ...]:
        if self.data.get("type") != "select":
            return ()
        parts = self.cleaned_data["options"].split(",")
        return tuple(part.strip() for part in parts if part.strip())


class CardFieldEditForm(forms.Form):
    """One edit of a field on Board settings (K257.1). on_card, off_card and
    remove name the state to end in, so a double submit lands there once;
    up and down move one place."""

    action = forms.ChoiceField(
        choices=[(a, a) for a in ("up", "down", "on_card", "off_card", "remove")]
    )


class VisibilityForm(forms.Form):
    """The Access page's "Who can open it" (K395.6). `confirm` is the
    second step of a change that would take the board from people. `team`
    is the board's team (K398.4): needed for Team, optional for Private,
    dropped for Workspace (domain team_for); "" is none."""

    visibility = forms.ChoiceField(choices=[(v.value, v.value) for v in BoardVisibility])
    team = forms.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
    confirm = forms.BooleanField(required=False)


class BoardMemberForm(forms.Form):
    """The Access page's "Add a person" (K395.6): one person of the workspace."""

    person_id = forms.IntegerField(min_value=1, max_value=2**63 - 1)


class ManageBoardsForm(forms.Form):
    """The "Boards" area's query string (K403): the tab, the search and the
    filters. Every field is optional text, so the form is always valid; a
    value it does not know (a word for a team, an unknown visibility)
    filters nothing, like a missing one."""

    tab = forms.CharField(required=False)
    q = forms.CharField(required=False)
    visibility = forms.CharField(required=False)
    team = forms.CharField(required=False)

    def board_filter(self) -> BoardFilter:
        self.is_valid()
        data = self.cleaned_data
        known = {visibility.value for visibility in BoardVisibility}
        return BoardFilter(
            archived=data["tab"] == "archived",
            q=data["q"],
            visibility=BoardVisibility(data["visibility"]) if data["visibility"] in known else None,
            team_id=parse_positive_id(data["team"]),
        )
