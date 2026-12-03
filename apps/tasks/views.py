from uuid import UUID

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import redirect_to_login
from django.http import (
    FileResponse,
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    JsonResponse,
)
from django.http.response import HttpResponseBase
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
    require_safe,
)
from django.views.decorators.vary import vary_on_headers

from apps.accounts.usecases import notification_preferences
from apps.agents.domain.actors import Actor, ActorKind
from apps.agents.domain.exceptions import (
    ActingAgentOnAnotherBoard,
    AgentArchived,
    AgentError,
    AgentNotFound,
    InvalidToken,
)
from apps.agents.usecases import check_reach
from apps.boards.domain.exceptions import (
    BoardArchived,
    BoardNotFound,
    ColumnNotFound,
    TooManyWatches,
)
from apps.boards.domain.links import board_path, card_path
from apps.boards.usecases import get_board, list_columns
from apps.dispatches.usecases import last_task_deliveries
from apps.integrations.domain.form_sending import client_ip
from apps.tasks.domain.attachments import (
    HTML_CONTENT_TYPE,
    MCP_MAX_BYTES,
    UI_MAX_BYTES,
    AttachmentInfo,
    check_size,
    content_disposition,
    requested_range,
    serves_inline,
)
from apps.tasks.domain.cards import TaskCard
from apps.tasks.domain.checklists import item_label
from apps.tasks.domain.dependencies import closed_column_ids, waiting_keys
from apps.tasks.domain.details import TaskDetail
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import (
    ApprovalRequestNotFound,
    ApprovalRequestSuperseded,
    ApprovalRequestWithdrawn,
    AssigneeHasNoAccess,
    AssigneeNotInWorkspace,
    AssigneeOnAnotherBoard,
    AttachmentError,
    AttachmentNotFound,
    AttachmentsNotConfigured,
    BoardTagLimit,
    ChecklistItemChanged,
    DependencyNotFound,
    DuplicateTagName,
    EmptyTagName,
    FileTooLarge,
    FileTypeNotAllowed,
    InvalidApprovalAnswer,
    InvalidComment,
    InvalidFieldValue,
    InvalidMention,
    InvalidTagColor,
    InvalidTagName,
    InvalidTaskDependency,
    InvalidTaskParent,
    InvalidTaskPosition,
    InvalidTaskTitle,
    ParentNotFound,
    RangeNotSatisfiable,
    ReportsNotAllowed,
    TagNameTooLong,
    TagNotFound,
    TagNotOnBoard,
    TaskBlocked,
    TaskError,
    TaskNotFound,
    TaskTagLimit,
    UploadLinkExpired,
    UploadLinkNotFound,
    UploadLinkUsed,
)
from apps.tasks.domain.mentions import MentionChip, MentionRef, autocomplete_json
from apps.tasks.domain.person_mentions import PersonMention
from apps.tasks.domain.previews import (
    TEXT_PREVIEW_BYTES,
    PreviewKind,
    build_preview,
    is_text_kind,
    navigation,
    preview_kind,
)
from apps.tasks.domain.report_page import Grouping, report_page
from apps.tasks.domain.tags import (
    MAX_TAGS_PER_TASK,
    PALETTE,
    PALETTE_LABELS,
    TagSummary,
    next_palette_color,
)
from apps.tasks.domain.timeline import TimelineItem, request_item, timeline_items
from apps.tasks.domain.waiting import WaitingTask
from apps.tasks.domain.work_reports import REPORT_DAYS
from apps.tasks.forms import (
    AddTaskForm,
    AnswerApprovalForm,
    AssigneeForm,
    ChecklistItemForm,
    CommentForm,
    DependenciesForm,
    EditTaskForm,
    FieldValueForm,
    LabelForm,
    LabelToggleForm,
    MentionsSeenForm,
    MoveTaskForm,
    ParentForm,
    ReportForm,
)
from apps.tasks.usecases import (
    add_attachment,
    add_comment,
    add_tag,
    answer_approval,
    archive_task,
    assign_task,
    attachments_enabled,
    create_tag,
    create_task,
    delete_tag,
    get_approval_request,
    get_task,
    get_task_card,
    get_watched_version,
    get_work_report,
    list_activity,
    list_assignable,
    list_attachments,
    list_board_mentions,
    list_card_fields,
    list_dependency_options,
    list_mentionable,
    list_my_mentions,
    list_parent_options,
    list_tags,
    list_tasks,
    list_waiting,
    mark_mentions_seen_for_person,
    move_task,
    open_attachment,
    open_attachment_with_token,
    read_attachment_chunk,
    remove_attachment,
    remove_tag,
    resolve_mentions,
    set_checklist_item,
    set_task_dependencies,
    set_task_parent,
    unarchive_task,
    unassign_task,
    update_tag,
    update_task,
    upload_with_link,
)
from apps.tasks.usecases.open_attachment import OpenedAttachment
from core.bearer import bearer_token
from core.canonical import moved_to
from core.people import person_from_user
from core.reach import check_form_ids
from core.workspace import (
    current_actor,
    current_viewer,
    current_workspace_id,
    reachable_board_ids,
)


def _is_htmx(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


@require_POST
def create_task_view(request: HttpRequest, column_id: int) -> HttpResponse:
    """'+ Add task' at the bottom of a column. With htmx: a fresh form plus
    the new card and count swapped out of band; the form again with the
    error and 422 when the title is invalid. Without JS: back to the board
    (`/boards/` reopens it), with the error flashed."""
    workspace_id = current_workspace_id(request)
    form = AddTaskForm(request.POST)
    form.is_valid()  # Always valid: the title rules are the use case's.
    title = form.cleaned_data["title"]
    try:
        task = create_task.execute(
            workspace_id, column_id, TaskData(title=title), actor=current_actor(request)
        )
    except ColumnNotFound as exc:
        raise Http404(str(exc)) from exc
    except InvalidTaskTitle as exc:
        if not _is_htmx(request):
            messages.error(request, str(exc))
            return redirect("core:my_boards")
        context = {"column_id": column_id, "title": title, "error": str(exc)}
        return render(request, "tasks/_add_task_form.html", context, status=422)
    if not _is_htmx(request):
        return redirect("core:my_boards")
    tasks = list_tasks.execute(workspace_id, task.column.board_id)
    context = {
        "column_id": column_id,
        # The card as the board draws it (key and display title, K68).
        "task": get_task_card.execute(workspace_id, task.id),
        "count": sum(1 for t in tasks if t.column_id == column_id),
        "created": True,
    }
    return render(request, "tasks/_task_created.html", context)


def _assignees_context(workspace_id: int, task_id: int) -> dict[str, object]:
    try:
        task = get_task_card.execute(workspace_id, task_id)
    except TaskNotFound as exc:
        raise Http404(str(exc)) from exc
    return {"task": task, "options": list_assignable.execute(workspace_id, task_id)}


def find_task_or_404(workspace_id: int, task_id: int) -> TaskDetail:
    """The task in full, through get_task (the same use case as the MCP
    tool); Http404 for a task outside the workspace."""
    try:
        return get_task.execute(workspace_id, task_id)
    except TaskNotFound as exc:
        raise Http404(str(exc)) from exc


def board_page_path(workspace_id: int, board_id: int) -> str:
    """The board's friendly page URL (K345)."""
    board = get_board.execute(workspace_id, board_id)
    return board_path(board.pk, board.name)


def card_page_path(workspace_id: int, task: TaskDetail) -> str:
    """The task's friendly page URL (K345), with its board's current name."""
    board = get_board.execute(workspace_id, task.board_id)
    return card_path(board.pk, board.name, task.id, task.key, task.title)


def task_timeline(workspace_id: int, task_id: int) -> list[TimelineItem]:
    """The task's timeline as the modal draws it, through list_activity (the
    same use case as the MCP tool), with times relative to now."""
    return timeline_items(list_activity.execute(workspace_id, task_id), timezone.now())


def waiting_item(task: TaskDetail, timeline: list[TimelineItem]) -> TimelineItem | None:
    """K392.2: the entry that asked the task's open request, which a quote
    of its question links to; None without one."""
    return None if task.waiting is None else request_item(timeline, task.waiting.id)


def task_mentions(
    request: HttpRequest,
    workspace_id: int,
    description: str = "",
    timeline: list[TimelineItem] | None = None,
) -> dict[MentionRef, MentionChip]:
    """How the mentions in the description and the timeline show to the
    signed-in person (K115): the current names, theirs marked. Every
    answer that draws either one passes this as `mentions`."""
    texts = [description]
    for item in timeline or ():
        texts += [item.entry.text, item.quote, item.message, item.mentioned]
    person = person_from_user(request.user)
    return resolve_mentions.execute(workspace_id, texts, None if person is None else person.id)


def task_modal_context(
    request: HttpRequest, workspace_id: int, task: TaskDetail
) -> dict[str, object]:
    """What the task modal draws: the task, its board's columns for "Move
    to", who can still be assigned, the newest webhook call to each agent
    about it, the timeline, how the mentions in it show and who a new
    mention can name (the @ autocomplete). Shared with the
    board's deep link (apps/boards/views.py)."""
    timeline = task_timeline(workspace_id, task.id)
    columns = list_columns.execute(workspace_id, task.board_id)
    mentionable = list_mentionable.execute(workspace_id, task.board_id)
    board = get_board.execute(workspace_id, task.board_id)
    return {
        "task": task,
        # K345: the address bar's URLs while the modal is open and after.
        "card_page_url": card_path(board.pk, board.name, task.id, task.key, task.title),
        "board_page_url": board_path(board.pk, board.name),
        "column_choices": columns,
        # K212.2: a blocked task's "Move to" disables the columns to its right.
        "closed_column_ids": closed_column_ids(
            [c.pk for c in columns], task.column_id, task.depends_on
        ),
        "waiting_keys": waiting_keys(task.depends_on),
        "options": list_assignable.execute(workspace_id, task.id),
        "deliveries": last_task_deliveries.execute(workspace_id, task.id),
        "timeline": timeline,
        "waiting_item": waiting_item(task, timeline),
        "mentions": task_mentions(request, workspace_id, task.description, timeline),
        # K115.6: who the @ autocomplete offers, as JSON and as avatars.
        "mentionable": mentionable,
        "mentionable_json": autocomplete_json(mentionable),
        "parent_options": list_parent_options.execute(workspace_id, task.id),
        "dependency_options": list_dependency_options.execute(workspace_id, task.id),
        # K257.3: the Fields rail and the long texts under the description.
        "card_fields": list_card_fields.execute(workspace_id, task.id),
        **attachments_context(workspace_id, task.id),
    }


def attachments_context(workspace_id: int, task_id: int) -> dict[str, object]:
    """What the modal's Attachments block draws (K85.3)."""
    return {
        "attachments": list_attachments.execute(workspace_id, task_id),
        "enabled": attachments_enabled.execute(),
        "max_bytes": UI_MAX_BYTES,
    }


@require_GET
@vary_on_headers("HX-Request")
def task_view(request: HttpRequest, task_id: int) -> HttpResponseBase:
    """The task modal. A card click (htmx) gets the dialog alone, to open
    over the board on screen. Anything else (a link from the 'Waiting on
    you' list, the redirect after a form posted without JS) goes to the
    board with the modal open, the task's deep link. A read-ahead (K89.2,
    `Purpose: prefetch` from tasks/modal.js on hover) leaves the flash
    messages alone: they belong to whatever is shown next. `Purpose`, not
    `Sec-Purpose`: fetch() drops the Sec- headers a page sets."""
    workspace_id = current_workspace_id(request)
    task = find_task_or_404(workspace_id, task_id)
    if not _is_htmx(request):
        # 302, not 301 (K345): this URL is also the modal's htmx fragment,
        # and a cached permanent redirect would turn a card click into the
        # whole page.
        return moved_to(request, card_page_path(workspace_id, task), permanent=False)
    prefetch = request.headers.get("Purpose") == "prefetch"
    context = {**task_modal_context(request, workspace_id, task), "poll": prefetch}
    return render(request, "tasks/_modal.html", context)


@require_GET
def task_live_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """The open modal's re-read when the board changed under it (K38): the
    dialog as task_view draws it, from which tasks/live.js takes the parts
    it may swap (never a field being edited nor the comment box). It never
    shows flash messages, which belong to the next page. A task outside the
    workspace is a bare 404, so the modal learns nothing about it."""
    workspace_id = current_workspace_id(request)
    try:
        task = get_task.execute(workspace_id, task_id)
    except TaskNotFound:
        return HttpResponse(status=404)
    context = {**task_modal_context(request, workspace_id, task), "poll": True}
    return render(request, "tasks/_modal.html", context)


@require_POST
def move_task_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """Move through the same move_task use case as the MCP tool. From the
    board's drag and drop (script, HX-Request): 204, or an error status that
    makes the board put the card back. From the panel without JS: back to
    the panel."""
    form = MoveTaskForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest(
            "Give a column and a position of 0 or more.", content_type="text/plain"
        )
    try:
        move_task.execute(
            current_workspace_id(request),
            task_id,
            form.cleaned_data["column_id"],
            form.cleaned_data["position"],
            actor=current_actor(request),
        )
    except TaskNotFound as exc:
        raise Http404(str(exc)) from exc
    except (ColumnNotFound, InvalidTaskPosition) as exc:
        return HttpResponse(str(exc), status=422, content_type="text/plain")
    except TaskBlocked as exc:
        # 409: the board puts the card back and says why in a toast (K212.2).
        return HttpResponse(str(exc), status=409, content_type="text/plain")
    if _is_htmx(request):
        return HttpResponse(status=204)
    return redirect("tasks:detail", task_id=task_id)


@require_POST
def edit_task_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """Inline edit in the task modal, through the same update_task use case
    as the MCP tool. With htmx: the edited field again, in read mode, plus
    "Title saved." (or "Description saved.") for the modal's live region;
    for a title or a description mention (K115) the domain refuses, the
    field in edit mode with the error and what was typed, and 422. Without
    JS: back to the modal, with a flash."""
    workspace_id = current_workspace_id(request)
    form = EditTaskForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Give a title or a description.")
    edit = form.edit()
    field = "title" if edit.title is not None else "description"
    error = ""
    try:
        update_task.execute(workspace_id, task_id, edit, actor=current_actor(request))
    except TaskNotFound as exc:
        raise Http404(str(exc)) from exc
    except (InvalidTaskTitle, InvalidMention) as exc:
        error = str(exc)
    if not _is_htmx(request):
        if error:
            messages.error(request, error)
        return redirect("tasks:detail", task_id=task_id)
    task = find_task_or_404(workspace_id, task_id)
    timeline = task_timeline(workspace_id, task_id)
    context = {
        "task": task,
        "error": error,
        "typed": edit.title if field == "title" else edit.description,
        "status": "" if error else f"{field.capitalize()} saved.",
        "timeline_oob": timeline,
        "mentions": task_mentions(request, workspace_id, task.description, timeline),
    }
    return render(request, f"tasks/_{field}_field.html", context, status=422 if error else 200)


@require_POST
def field_value_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """One editor of the open card's Fields section (K257.3), saved when
    the person leaves it, through the same update_task use case as the MCP
    tool. With htmx: the editor again, plus "<Field> saved." (or
    "cleared.") for the modal's live region and the timeline out of band,
    whose entries from this save are marked new; for a value the field
    refuses, the editor with the error and what was typed, and 422. Without
    JS: back to the modal, with a flash."""
    form = FieldValueForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Give a field and its value.")
    workspace_id = current_workspace_id(request)
    edit = form.edit()
    key, typed = form.cleaned_data["key"], form.cleaned_data["value"]
    # Entries written from here on are this save's: the timeline marks them.
    saved_from = timezone.now()
    error = ""
    try:
        update_task.execute(workspace_id, task_id, edit, actor=current_actor(request))
    except TaskNotFound as exc:
        raise Http404(str(exc)) from exc
    except InvalidFieldValue as exc:
        error = str(exc)
    if not _is_htmx(request):
        if error:
            messages.error(request, error)
        return redirect("tasks:detail", task_id=task_id)
    field = list_card_fields.execute(workspace_id, task_id).find(key)
    if field is None:
        # A key the board does not have (or archived): no editor to answer.
        return HttpResponse(error, status=422, content_type="text/plain")
    task = find_task_or_404(workspace_id, task_id)
    context: dict[str, object] = {"task": task, "field": field, "error": error, "typed": typed}
    if not error:
        timeline = task_timeline(workspace_id, task_id)
        verb = "saved" if field.value else "cleared"
        context |= {
            "status": f"{field.spec.name} {verb}.",
            "timeline_oob": timeline,
            "fresh_from": saved_from,
            "mentions": task_mentions(request, workspace_id, task.description, timeline),
        }
    return render(request, "tasks/_card_field.html", context, status=422 if error else 200)


@require_POST
def checklist_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """A checkbox of the description (K34), through the same
    set_checklist_item use case as the MCP tool. With htmx: the field again,
    plus "Checked “<item>”." for the live region and the timeline, out of
    band; when the description changed since the page was drawn, the field
    as it is now with the conflict alert and 409 (nothing saved). Without
    JS: back to the modal, with a flash."""
    form = ChecklistItemForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Give the item, its text and its state.")
    workspace_id = current_workspace_id(request)
    change = form.change()
    conflict = False
    try:
        set_checklist_item.execute(workspace_id, task_id, change, actor=current_actor(request))
    except TaskNotFound as exc:
        raise Http404(str(exc)) from exc
    except ChecklistItemChanged as exc:
        if not _is_htmx(request):
            messages.error(request, str(exc))
        conflict = True
    if not _is_htmx(request):
        return redirect("tasks:detail", task_id=task_id)
    verb = "Checked" if change.checked else "Unchecked"
    task = find_task_or_404(workspace_id, task_id)
    timeline = None if conflict else task_timeline(workspace_id, task_id)
    context = {
        "task": task,
        "checklist_conflict": conflict,
        "status": "" if conflict else f"{verb} “{item_label(change.item_text)}”.",
        "timeline_oob": timeline,
        "mentions": task_mentions(request, workspace_id, task.description, timeline),
    }
    return render(
        request, "tasks/_description_field.html", context, status=409 if conflict else 200
    )


@require_POST
def move_to_column_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """ "Move to" in the task modal: to the bottom of a column, through the
    same move_task use case as drag and drop and the MCP tool. With htmx:
    the form again, plus the new column name and "Moved to <column>." out
    of band; the form with the error and 422 for a column not on the
    task's board. Without JS: back to the modal."""
    form = MoveTaskForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Choose a column.")
    workspace_id = current_workspace_id(request)
    error = ""
    try:
        move_task.execute(
            workspace_id, task_id, form.cleaned_data["column_id"], actor=current_actor(request)
        )
    except TaskNotFound as exc:
        raise Http404(str(exc)) from exc
    except (ColumnNotFound, TaskBlocked) as exc:
        error = str(exc)
    if not _is_htmx(request):
        if error:
            messages.error(request, error)
        return redirect("tasks:detail", task_id=task_id)
    task = find_task_or_404(workspace_id, task_id)
    modal = task_modal_context(request, workspace_id, task)
    context = {
        **modal,
        "error": error,
        "status": "" if error else f"Moved to {task.column_name}.",
        "timeline_oob": modal["timeline"],
    }
    return render(request, "tasks/_move_to.html", context, status=422 if error else 200)


def _change_assignees(request: HttpRequest, task_id: int, *, add: bool) -> HttpResponse:
    """Assign or unassign through the same use cases as the MCP tools. With
    htmx: the Assignees block again (422 with the domain message for someone
    outside the workspace). Without JS: back to the panel."""
    workspace_id = current_workspace_id(request)
    form = AssigneeForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Choose a person or an agent.")
    assignee = form.cleaned_data["assignee"]
    error, status = "", 200
    try:
        if assignee.kind == ActorKind.AGENT:
            # Out of reach reads like an agent that does not exist, never
            # "belongs to board <name>" (K395.4 review).
            check_form_ids(
                request, check_reach.agent, assignee.id, lambda _: AssigneeNotInWorkspace()
            )
        if add:
            assign_task.execute(workspace_id, task_id, assignee, actor=current_actor(request))
        else:
            unassign_task.execute(workspace_id, task_id, assignee, actor=current_actor(request))
    except TaskNotFound as exc:
        raise Http404(str(exc)) from exc
    except (AssigneeNotInWorkspace, AssigneeOnAnotherBoard, AssigneeHasNoAccess) as exc:
        error, status = str(exc), 422
    if not _is_htmx(request):
        if error:
            messages.error(request, error)
        return redirect("tasks:detail", task_id=task_id)
    timeline = task_timeline(workspace_id, task_id)
    context = {
        **_assignees_context(workspace_id, task_id),
        "error": error,
        "autofocus": True,
        "timeline_oob": timeline,
        "mentions": task_mentions(request, workspace_id, timeline=timeline),
    }
    return render(request, "tasks/_assignees.html", context, status=status)


@require_POST
def assign_view(request: HttpRequest, task_id: int) -> HttpResponse:
    return _change_assignees(request, task_id, add=True)


@require_POST
def unassign_view(request: HttpRequest, task_id: int) -> HttpResponse:
    return _change_assignees(request, task_id, add=False)


@require_POST
def comment_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """The modal's comment box, through the same add_comment use case as the
    MCP tool. With htmx: an empty box again, plus the timeline and "Comment
    posted." out of band; for a refused comment (empty, too long, a NUL,
    a mention of someone who cannot be mentioned, K115),
    the box with the error and what was typed, without the NUL (422).
    Without JS: back to the modal, with a flash."""
    workspace_id = current_workspace_id(request)
    form = CommentForm(request.POST)
    form.is_valid()  # Always valid: the comment rules are the use case's.
    text = form.cleaned_data["text"]
    error = ""
    try:
        add_comment.execute(workspace_id, task_id, text, actor=current_actor(request))
    except TaskNotFound as exc:
        raise Http404(str(exc)) from exc
    except (InvalidComment, InvalidMention) as exc:
        error = str(exc)
    if not _is_htmx(request):
        if error:
            messages.error(request, error)
        return redirect("tasks:detail", task_id=task_id)
    timeline = None if error else task_timeline(workspace_id, task_id)
    context = {
        "task": find_task_or_404(workspace_id, task_id),
        "error": error,
        # A NUL cannot go back into the HTML (it shows as "\ufffd"): drop it (K36).
        "typed": text.replace("\x00", "") if error else "",
        "status": "" if error else "Comment posted.",
        "timeline_oob": timeline,
        "mentions": task_mentions(request, workspace_id, timeline=timeline),
    }
    return render(request, "tasks/_comment_form.html", context, status=422 if error else 200)


def _signed_in_actor(request: HttpRequest) -> Actor:
    # LoginRequiredMiddleware guarantees a signed-in user here.
    person = person_from_user(request.user)
    assert person is not None
    return Actor.person(person.id)


@require_POST
def mentions_seen_view(request: HttpRequest) -> HttpResponse:
    """Opening the top bar's @ panel (K115.5): the person's mentions cursor
    moves to the newest mention the panel showed (`until`), through the
    UI-only mark_mentions_seen_for_person (ADR-001). Back: the button
    without the count and the avatar menu's counts (K408.2), out of band;
    the panel keeps its "New" marks."""
    form = MentionsSeenForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Give until as a timeline id.")
    workspace_id, person_id = current_workspace_id(request), _signed_in_actor(request).id
    mark_mentions_seen_for_person.execute(workspace_id, person_id, form.cleaned_data["until"])
    panel = list_my_mentions.execute(workspace_id, person_id, within=reachable_board_ids(request))
    context = {"mentions_panel": panel}
    return render(request, "tasks/_mentions_seen.html", context)


@require_GET
def board_notifications_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """What the browser may notify about on the board the person has open,
    with or without a card over it (K232.2, K241, core/static/js/notify.js):
    the mentions of them and the open approval requests on any of its
    cards, as JSON. 204 while both their notifications and their sound are
    off (the chime needs no notification, K238.2), and for an archived
    board (K157). A board outside the workspace is a bare 404, as for the
    live poll."""
    person_id = _signed_in_actor(request).id
    choice = notification_preferences.execute(person_id)
    if not (choice.browser or choice.sound):
        return HttpResponse(status=204)
    workspace_id = current_workspace_id(request)
    try:
        board = get_board.execute(workspace_id, board_id)
    except BoardNotFound:
        return HttpResponse(status=404)
    if board.archived_at is not None:
        return HttpResponse(status=204)
    return JsonResponse(
        {
            "board_id": board.id,
            "board_name": board.name,
            "browser": choice.browser,
            "sound": choice.sound,
            "mentions": [
                _mention_json(board.id, board.name, mention)
                for mention in list_board_mentions.execute(workspace_id, person_id, board.id)
            ],
            "approvals": [
                _approval_json(waiting)
                # K413 (D5): a request asking someone else notifies only them.
                for waiting in list_waiting.execute(workspace_id, board.id, within={board.id})
                .for_person(person_id)
                .tasks
            ],
        }
    )


def _mention_json(board_id: int, board_name: str, mention: PersonMention) -> dict[str, object]:
    card = card_path(board_id, board_name, mention.task_id, mention.task_key, mention.task_title)
    return {
        "id": mention.entry_id,
        "task_id": mention.task_id,
        "task_key": mention.task_key,
        "task_title": mention.task_title,
        "author": mention.author.name,
        "preview": mention.preview,
        "url": f"{card}#entry-{mention.entry_id}",
    }


def _approval_json(waiting: WaitingTask) -> dict[str, object]:
    return {
        "id": waiting.request.id,
        "task_id": waiting.task_id,
        "task_key": waiting.task_key,
        "task_title": waiting.task_title,
        "agent": waiting.request.agent_name,
        "question": waiting.request.question,
        "url": card_path(
            waiting.board_id,
            waiting.board_name,
            waiting.task_id,
            waiting.task_key,
            waiting.task_title,
        ),
    }


@require_POST
def answer_approval_view(request: HttpRequest, request_id: int) -> HttpResponse:
    """Approve or reply through the same answer_approval use case as the MCP
    tools. From the card (htmx): the card again, without its wait box, or
    with the task's current request and the error (422) when the one on
    screen was superseded or withdrawn (its agent was archived, K109); plus the top-bar counter, out of band. From the panel without JS: back to the panel,
    with a flash; it shows the current request, if any. From the modal (htmx
    into #task-wait-slot, K164): in place, see _modal_answered."""
    workspace_id = current_workspace_id(request)
    form = AnswerApprovalForm(request.POST)
    if not form.is_valid() and not form.choice_error():
        return HttpResponseBadRequest("Choose approve or reply.")
    approve = form.cleaned_data["action"]
    try:
        task_id, error = _answer(request, workspace_id, request_id, form)
    except ApprovalRequestNotFound as exc:
        raise Http404(str(exc)) from exc
    if not _is_htmx(request):
        if error:
            messages.error(request, error)
        else:
            messages.success(request, "Approved." if approve else "Reply sent.")
        return redirect("tasks:detail", task_id=task_id)
    if request.headers.get("HX-Target") == "task-wait-slot":
        return _modal_answered(request, workspace_id, task_id, error, approve)
    context = {
        "task": get_task_card.execute(workspace_id, task_id),
        "error": error,
        # The card sits on its own board's page, so the counter is that board's (K161).
        "waiting": list_waiting.execute(workspace_id, within=reachable_board_ids(request))
        .for_person(_signed_in_actor(request).id)
        .seen_from(find_task_or_404(workspace_id, task_id).board_id),
    }
    return render(request, "tasks/_card_answered.html", context, status=422 if error else 200)


def _answer(
    request: HttpRequest, workspace_id: int, request_id: int, form: AnswerApprovalForm
) -> tuple[int, str]:
    """The answered request's task, and why it was refused ("" if it was
    not). Raises ApprovalRequestNotFound."""
    error = form.choice_error()
    if not error:
        data = form.cleaned_data
        try:
            answered = answer_approval.execute(
                _signed_in_actor(request),
                workspace_id,
                request_id,
                data["action"],
                data["text"],
                data["choices"],
            )
            return answered.task_id, ""
        except (ApprovalRequestSuperseded, ApprovalRequestWithdrawn, InvalidApprovalAnswer) as exc:
            error = str(exc)
    return get_approval_request.execute(workspace_id, request_id).task_id, error


def _modal_answered(
    request: HttpRequest, workspace_id: int, task_id: int, error: str, approve: bool
) -> HttpResponse:
    """K164: the modal answers in place. Its wait slot again (empty, or the
    task's current request with the error, 422), plus out of band the
    timeline with the answer, the live region and the top-bar counter."""
    task = find_task_or_404(workspace_id, task_id)
    timeline = task_timeline(workspace_id, task_id)
    context = {
        "task": task,
        "error": error,
        "status": "" if error else ("Approved." if approve else "Reply sent."),
        "timeline_oob": timeline,
        "waiting_item": waiting_item(task, timeline),
        "mentions": task_mentions(request, workspace_id, timeline=timeline),
        # The modal sits on its task's board, so the counter is that board's (K161).
        "waiting": list_waiting.execute(workspace_id, within=reachable_board_ids(request))
        .for_person(_signed_in_actor(request).id)
        .seen_from(task.board_id),
    }
    return render(request, "tasks/_modal_answered.html", context, status=422 if error else 200)


def _archive_response(
    request: HttpRequest, workspace_id: int, task_id: int, status: str
) -> HttpResponse:
    """The task modal's archive control again, plus out of band: the status
    for the live region, the archived note, "Move to" (a hint while
    archived) and the timeline with the new entry."""
    task = find_task_or_404(workspace_id, task_id)
    modal = task_modal_context(request, workspace_id, task)
    context = {**modal, "status": status, "timeline_oob": modal["timeline"]}
    return render(request, "tasks/_archive.html", context)


def _with_subtasks(cascaded: tuple[int, ...]) -> str:
    """How a status names the subtasks a parent took along (K54.2)."""
    if not cascaded:
        return ""
    return f" with {len(cascaded)} subtask{'' if len(cascaded) == 1 else 's'}"


def _safe_next(request: HttpRequest) -> str | None:
    """Where a Restore from the "Archived" list goes back to: a path on
    this site only (an open redirect otherwise)."""
    target = request.POST.get("next", "")
    allowed = url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure())
    return target if target and allowed else None


@require_POST
def archive_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """Archive from the task modal (#20), through the same use case as the
    MCP `archive_tasks` tool. With htmx: the control swapped in place (the
    board drops the card when the modal closes). Without JS: back to the
    board, which no longer shows it."""
    workspace_id = current_workspace_id(request)
    task = find_task_or_404(workspace_id, task_id)
    _, cascaded = archive_task.execute(workspace_id, task_id, actor=current_actor(request))
    with_subtasks = _with_subtasks(cascaded)
    if _is_htmx(request):
        return _archive_response(request, workspace_id, task_id, f"Task archived{with_subtasks}.")
    messages.success(request, f"Archived “{task.title}”{with_subtasks}.")
    return redirect(board_page_path(workspace_id, task.board_id))


@require_POST
def unarchive_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """Restore from the task modal or the board's "Archived" list (#20),
    through the same use case as the MCP `unarchive_task` tool. With htmx:
    the modal's control in place. Without JS: back to the list it came from
    (`next`), else to the board."""
    workspace_id = current_workspace_id(request)
    task = find_task_or_404(workspace_id, task_id)
    _, cascaded = unarchive_task.execute(workspace_id, task_id, actor=current_actor(request))
    with_subtasks = _with_subtasks(cascaded)
    if _is_htmx(request):
        return _archive_response(
            request, workspace_id, task_id, f"Task restored to {task.column_name}{with_subtasks}."
        )
    messages.success(request, f"Restored “{task.title}” to {task.column_name}{with_subtasks}.")
    return redirect(_safe_next(request) or board_page_path(workspace_id, task.board_id))


def _subtask_response(
    request: HttpRequest, workspace_id: int, task_id: int, **context: object
) -> HttpResponse:
    """The modal's Subtasks section again (K54.4), with `error` (422) or
    `status` for the live region."""
    task = find_task_or_404(workspace_id, task_id)
    status = 422 if context.get("error") else 200
    return render(request, "tasks/_subtasks.html", {"task": task, **context}, status=status)


@require_POST
def add_subtask_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """ "Add subtask" in the parent's modal (K54.4): create_task with the
    parent, in its column, as the MCP tool does with `parent_id`. With
    htmx: the Subtasks section again; with the domain error and 422 when
    refused. Without JS: back to the modal, with a flash."""
    workspace_id = current_workspace_id(request)
    find_task_or_404(workspace_id, task_id)
    form = AddTaskForm(request.POST)
    form.is_valid()  # Always valid: the title rules are the use case's.
    title = form.cleaned_data["title"]
    try:
        create_task.execute(
            workspace_id,
            None,
            TaskData(title=title),
            actor=current_actor(request),
            parent_id=task_id,
        )
    except (InvalidTaskTitle, InvalidTaskParent) as exc:
        if not _is_htmx(request):
            messages.error(request, str(exc))
            return redirect("tasks:detail", task_id=task_id)
        return _subtask_response(request, workspace_id, task_id, error=str(exc), title=title)
    if not _is_htmx(request):
        messages.success(request, "Subtask added.")
        return redirect("tasks:detail", task_id=task_id)
    return _subtask_response(request, workspace_id, task_id, status_text="Subtask added.")


@require_POST
def set_parent_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """The modal's Parent picker and "Remove from parent" (K54.4), through
    the same set_task_parent use case as the MCP tool. With htmx: the
    Parent block again, plus out of band the breadcrumb, the status and
    the timeline; with the domain error and 422 when refused. Without JS:
    back to the modal, with a flash."""
    workspace_id = current_workspace_id(request)
    find_task_or_404(workspace_id, task_id)
    form = ParentForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Give a task id, or nothing to remove the parent.")
    parent_id = form.cleaned_data["parent_id"]
    error = ""
    try:
        check_form_ids(request, check_reach.task, parent_id, lambda _: ParentNotFound())
        set_task_parent.execute(workspace_id, task_id, parent_id, actor=current_actor(request))
    except InvalidTaskParent as exc:
        error = str(exc)
    status_text = "" if error else ("Parent set." if parent_id else "Removed from parent.")
    if not _is_htmx(request):
        if error:
            messages.error(request, error)
        else:
            messages.success(request, status_text)
        return redirect("tasks:detail", task_id=task_id)
    task = find_task_or_404(workspace_id, task_id)
    modal = task_modal_context(request, workspace_id, task)
    context = {
        **modal,
        "error": error,
        "status_text": status_text,
        "timeline_oob": modal["timeline"],
    }
    return render(request, "tasks/_parent.html", context, status=422 if error else 200)


@require_POST
def set_dependencies_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """The detail's "Depends on" block (K212): "Add" and each remove button, which post
    the whole list, through the same set_task_dependencies use case as the
    MCP tool. With htmx: the block again, plus out of band the status and
    the timeline; with the domain error and 422 when refused. Without JS:
    back to the modal, with a flash."""
    workspace_id = current_workspace_id(request)
    find_task_or_404(workspace_id, task_id)
    form = DependenciesForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Give task ids.")
    error = ""
    depends_on = form.cleaned_data["depends_on"]
    try:
        check_form_ids(request, check_reach.task, depends_on, lambda _: DependencyNotFound())
        set_task_dependencies.execute(
            workspace_id, task_id, depends_on, actor=current_actor(request)
        )
    except InvalidTaskDependency as exc:
        error = str(exc)
    status_text = "" if error else "Dependencies saved."
    if not _is_htmx(request):
        if error:
            messages.error(request, error)
        else:
            messages.success(request, status_text)
        return redirect("tasks:detail", task_id=task_id)
    task = find_task_or_404(workspace_id, task_id)
    modal = task_modal_context(request, workspace_id, task)
    context = {
        **modal,
        "error": error,
        "status_text": status_text,
        "timeline_oob": modal["timeline"],
    }
    return render(request, "tasks/_dependencies.html", context, status=422 if error else 200)


def _as_download(response: HttpResponseBase, attachment: AttachmentInfo) -> HttpResponseBase:
    response["Content-Disposition"] = content_disposition(
        attachment.filename, inline=serves_inline(attachment.content_type)
    )
    return response


def _whole_file(opened: OpenedAttachment) -> HttpResponseBase:
    response = FileResponse(opened.file, content_type=opened.attachment.content_type)
    return _as_download(response, opened.attachment)


def _wanted_range(request: HttpRequest, size: int) -> tuple[int, int] | None:
    """The piece the Range header asks for (domain.requested_range), or None
    for the whole file. If-Range names a validator: we send none (no ETag,
    no Last-Modified), so it cannot match and the whole file is the answer."""
    header = request.headers.get("Range")
    if header is None or "If-Range" in request.headers:
        return None
    return requested_range(header, size)


def _session_download(
    request: HttpRequest, workspace_id: int, attachment_id: UUID
) -> HttpResponseBase:
    """The whole file (200), the piece a Range asks for (206, K311, read
    through read_attachment_chunk: one ranged GET of at most one piece), or
    416 for a range that is not one range of bytes inside the file."""
    opened = open_attachment.execute(workspace_id, attachment_id)
    try:
        wanted = _wanted_range(request, opened.attachment.size)
    except RangeNotSatisfiable as exc:
        opened.file.close()
        refused = HttpResponse(status=416)
        refused["Content-Range"] = f"bytes */{exc.size}"
        return refused
    if wanted is None:
        response = _whole_file(opened)
    else:
        opened.file.close()
        offset, length = wanted
        chunk = read_attachment_chunk.execute(
            workspace_id, attachment_id, offset=offset, length=length
        )
        response = _as_download(
            HttpResponse(chunk.data, status=206, content_type=chunk.attachment.content_type),
            chunk.attachment,
        )
        response["Content-Range"] = chunk.content_range
    response["Accept-Ranges"] = "bytes"
    return response


@login_not_required
@require_safe
def attachment_view(request: HttpRequest, attachment_id: UUID, filename: str) -> HttpResponseBase:
    """`GET /files/<id>/<name>`: an attachment's bytes (K85.2), for a person
    signed in to its workspace or an agent with an MCP token of it
    (`Authorization: Bearer`). `name` is only for reading: the id finds
    the file, so whatever it says changes nothing.

    Public to the login middleware because an agent has no session; a
    request with neither goes to the login page. Anything the caller may
    not see (another workspace, removed, unknown, a bad token) is the same
    404, so ids cannot be probed. The headers keep the browser from running
    anything: nosniff, a CSP that allows nothing in a sandbox, `inline`
    only for the four image types and audio and video (K311), private caching.

    With a session it takes a Range header (K311), so a <video> or <audio>
    can seek; by token the file comes whole (agents read pieces with
    get_attachment).
    """
    token = bearer_token(request)
    if token is None and not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    try:
        if token is None:
            # No sign-in middleware here (@login_not_required), so no
            # BoardReachMiddleware either: the view checks the file (K395.5).
            check_reach.attachment(current_viewer(request), attachment_id)
            response = _session_download(request, current_workspace_id(request), attachment_id)
        else:
            response = _whole_file(open_attachment_with_token.execute(token, attachment_id))
    except (InvalidToken, AttachmentNotFound) as exc:
        raise Http404 from exc
    except AttachmentsNotConfigured:
        return HttpResponse("Attachments are not configured on this server.", status=503)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response["Cache-Control"] = "private"
    return response


def _attachment_preview(workspace_id: int, attachment_id: UUID) -> dict[str, object]:
    """What the preview draws: the file's preview and its neighbours."""
    opened = open_attachment.execute(workspace_id, attachment_id)
    # Only the metadata: a text file is read in one ranged piece below. On R2
    # this open is a HEAD; kept rather than a preview use case of its own,
    # since the get_attachment use cases already decide who may see the file.
    opened.file.close()
    attachment = opened.attachment
    data = b""
    if is_text_kind(preview_kind(attachment.content_type, attachment.filename)):
        data = read_attachment_chunk.execute(
            workspace_id, attachment_id, offset=0, length=TEXT_PREVIEW_BYTES
        ).data
    siblings = list_attachments.execute(workspace_id, attachment.task_id)
    return {
        "preview": build_preview(attachment, data),
        "nav": navigation(siblings, attachment.id),
    }


@require_safe
def attachment_preview_view(
    request: HttpRequest, attachment_id: UUID, filename: str
) -> HttpResponse:
    """`GET /files/<id>/<name>/preview` (K308.1): the file shown, not
    downloaded. A page for a person with a session (no Bearer: agents read
    the bytes with get_attachment); with htmx, the viewer's fragment alone.
    Whatever the caller may not see is the same 404 as /files. Through the
    use cases of `get_attachment` and `list_attachments`, so no new tool.
    The page keeps the app's headers: it is never framed. The fragment
    carries the viewer's Close and "Open in new tab" (K308.2, tasks/viewer.js);
    both answers share the URL, hence `Vary: HX-Request`."""
    workspace_id = current_workspace_id(request)
    try:
        context = _attachment_preview(workspace_id, attachment_id)
    except (AttachmentNotFound, TaskNotFound) as exc:
        raise Http404 from exc
    except AttachmentsNotConfigured:
        return HttpResponse("Attachments are not configured on this server.", status=503)
    in_viewer = _is_htmx(request)
    template = "tasks/_attachment_preview.html" if in_viewer else "tasks/attachment_preview.html"
    response = render(request, template, {**context, "in_viewer": in_viewer})
    patch_vary_headers(response, ["HX-Request"])
    return response


@require_safe
@xframe_options_sameorigin
def attachment_inline_view(
    request: HttpRequest, attachment_id: UUID, filename: str
) -> HttpResponseBase:
    """`GET /files/<id>/<name>/inline` (K308.3): a PDF's bytes for the
    preview's <iframe>, the app's only framed response. Session only, and
    the same 404 as /files for what the caller may not see; any type but
    PDF is 404 too, so /files stays the one way to the bytes. Only the app
    may frame it (SAMEORIGIN and frame-ancestors 'self'); no `sandbox`, since
    Chrome will not show a PDF in a sandboxed document. Through the
    use case of get_attachment, so no new tool."""
    try:
        opened = open_attachment.execute(current_workspace_id(request), attachment_id)
    except AttachmentNotFound as exc:
        raise Http404 from exc
    except AttachmentsNotConfigured:
        return HttpResponse("Attachments are not configured on this server.", status=503)
    attachment = opened.attachment
    if preview_kind(attachment.content_type, attachment.filename) is not PreviewKind.PDF:
        opened.file.close()
        raise Http404
    response = FileResponse(opened.file, content_type=attachment.content_type)
    response["Content-Disposition"] = content_disposition(attachment.filename, inline=True)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "frame-ancestors 'self'"
    response["Cache-Control"] = "private"
    return response


# K312: no script, form, popup, plugin or top navigation (the bare `sandbox`
# also gives the page an opaque origin, so no cookie or storage of the app),
# nothing fetched but data: images, no <base> (default-src does not cover it:
# it would send the page's relative links elsewhere), and framed only by the app.
SANDBOX_CSP = (
    "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "base-uri 'none'; frame-ancestors 'self'"
)


@require_safe
@xframe_options_sameorigin
def attachment_sandbox_view(
    request: HttpRequest, attachment_id: UUID, filename: str
) -> HttpResponseBase:
    """`GET /files/<id>/<name>/sandbox` (K312): an HTML file's first
    TEXT_PREVIEW_BYTES for the preview's <iframe sandbox="">. The CSP
    sandbox holds even when the URL is opened on its own, outside the frame.
    Session only, the same 404 as /files for what the caller may not see,
    and 404 for any type but HTML. Through the use cases of get_attachment,
    so no new tool.

    Served only as an <iframe>'s document (`Sec-Fetch-Dest: iframe`): opened
    top-level, or by a browser that sends no Fetch Metadata, it is 404, so
    nothing rests on the CSP sandbox alone and the app's URL never shows
    someone's page as a page of its own."""
    if request.headers.get("Sec-Fetch-Dest") != "iframe":
        raise Http404
    workspace_id = current_workspace_id(request)
    try:
        opened = open_attachment.execute(workspace_id, attachment_id)
        opened.file.close()
        attachment = opened.attachment
        if preview_kind(attachment.content_type, attachment.filename) is not PreviewKind.HTML:
            raise Http404
        chunk = read_attachment_chunk.execute(
            workspace_id, attachment_id, offset=0, length=TEXT_PREVIEW_BYTES
        )
    except AttachmentNotFound as exc:
        raise Http404 from exc
    except AttachmentsNotConfigured:
        return HttpResponse("Attachments are not configured on this server.", status=503)
    response = HttpResponse(chunk.data, content_type=HTML_CONTENT_TYPE)
    response["Content-Disposition"] = content_disposition(attachment.filename, inline=True)
    response["Content-Security-Policy"] = SANDBOX_CSP
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private"
    patch_vary_headers(response, ["Sec-Fetch-Dest"])
    return response


# One file per request from tasks/attachments.js; the no-JS form may send
# several, which together must fit too. Room for the multipart envelope.
MAX_UPLOAD_REQUEST_BYTES = UI_MAX_BYTES + 64 * 1024


def _upload_too_large(request: HttpRequest, limit: int = MAX_UPLOAD_REQUEST_BYTES) -> bool:
    declared = request.META.get("CONTENT_LENGTH") or "0"
    # A byte count, not an id (no cap, 0 allowed): ASCII digits only, since
    # "²".isdigit() is True and int("²") raises (K192).
    return declared.isascii() and declared.isdigit() and int(declared) > limit


def _attach_files(
    request: HttpRequest, workspace_id: int, task_id: int
) -> tuple[list[AttachmentInfo], list[str]]:
    """Attach each uploaded file: the attachments stored and the errors, one
    line per refused file."""
    uploads = request.FILES.getlist("file")
    if not uploads:
        return [], ["Choose a file to attach."]
    attached, errors = [], []
    for upload in uploads:
        name = upload.name or ""
        try:
            # Before reading it: a file over the limit is never loaded.
            check_size(upload.size or 0, UI_MAX_BYTES)
            stored = add_attachment.execute(
                workspace_id,
                task_id,
                name,
                upload.read(),
                limit=UI_MAX_BYTES,
                actor=current_actor(request),
            )
        except AttachmentsNotConfigured:
            raise  # Not about this file: the whole request is refused (503).
        except AttachmentError as exc:
            errors.append(f"{name}: {exc}")
        else:
            attached.append(stored)
    return attached, errors


def _attachments_answer(
    request: HttpRequest, workspace_id: int, task_id: int, error: str, status: int, changed: bool
) -> HttpResponse:
    if not _is_htmx(request):
        if error:
            for line in error.splitlines():
                messages.error(request, line)
        return redirect("tasks:detail", task_id=task_id)
    timeline = task_timeline(workspace_id, task_id) if changed else None
    context = {
        "task": find_task_or_404(workspace_id, task_id),
        **attachments_context(workspace_id, task_id),
        "error": error,
        "timeline_oob": timeline,
        "mentions": task_mentions(request, workspace_id, timeline=timeline),
    }
    return render(request, "tasks/_attachments.html", context, status=status)


@require_POST
def attachments_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """'+ Attach file' and files dropped on the modal (K85.3), through the
    same add_attachment use case as the MCP tool, with the UI's 10 MB limit.
    The answer is the Attachments block again plus the timeline out of
    band; refused files are listed in it (422), a request over the limit is
    refused before its files are read (413), and a server without storage
    says so (503). Without JS: back to the modal, with flashes."""
    workspace_id = current_workspace_id(request)
    find_task_or_404(workspace_id, task_id)
    if _upload_too_large(request):
        error, status = f"{FileTooLarge(UI_MAX_BYTES)}", 413
        return _attachments_answer(request, workspace_id, task_id, error, status, False)
    try:
        attached, errors = _attach_files(request, workspace_id, task_id)
    except AttachmentsNotConfigured as exc:
        return _attachments_answer(request, workspace_id, task_id, str(exc), 503, False)
    status = 422 if errors else 200
    response = _attachments_answer(
        request, workspace_id, task_id, "\n".join(errors), status, bool(attached)
    )
    if len(attached) == 1 and not errors:
        # K91: which row is the new file, for the paste/drop script. An id
        # is ASCII; a file name may not fit in a header.
        response["X-Attachment-Id"] = str(attached[0].id)
    return response


@require_POST
def remove_attachment_view(request: HttpRequest, task_id: int, attachment_id: UUID) -> HttpResponse:
    """Remove from the ⋯ menu (K85.3), through the same remove_attachment use
    case as the MCP tool; the htmx answer is the block again plus the
    timeline. One already removed (by someone else meanwhile) just leaves
    the list: the block is drawn fresh, with a note."""
    workspace_id = current_workspace_id(request)
    find_task_or_404(workspace_id, task_id)
    error = ""
    try:
        remove_attachment.execute(workspace_id, attachment_id, actor=current_actor(request))
    except AttachmentNotFound:
        error = "That file was already removed."
    status = 422 if error else 200
    return _attachments_answer(request, workspace_id, task_id, error, status, not error)


# The MCP tools return keys. The labels popover says the design's sentences.
_LABEL_ERRORS = {
    "empty_name": "Enter a name for the label.",
    "name_too_long": "Enter a name up to 32 characters.",
    "duplicate_name": "A label with this name already exists on this board.",
    "invalid_color": "Choose a colour.",
    "board_tag_limit": "This board already has 50 labels.",
    "task_tag_limit": "A card can have up to 20 labels.",
}
_LABEL_FIELD_ERRORS = (
    EmptyTagName,
    TagNameTooLong,
    InvalidTagName,
    InvalidTagColor,
    DuplicateTagName,
    BoardTagLimit,
)


def _label_error(exc: BaseException) -> str:
    text = str(exc)
    return _LABEL_ERRORS.get(text, text)


def _shown_color(color: str, fallback: str) -> str:
    key = color.strip().lower()
    return key if key in PALETTE_LABELS else fallback


def _label_state(
    request: HttpRequest, task_id: int
) -> tuple[int, TaskDetail, list[TagSummary], TaskCard, str]:
    """The open card, its board's labels and the board card, or 404."""
    workspace_id = current_workspace_id(request)
    task = find_task_or_404(workspace_id, task_id)
    tags = list_tags.execute(workspace_id, task.board_id)
    card = get_task_card.execute(workspace_id, task_id)
    board_name = get_board.execute(workspace_id, task.board_id).name
    return workspace_id, task, tags, card, board_name


def _tag_or_404(tags: list[TagSummary], tag_id: int) -> TagSummary:
    """A label of this card's board. Another board's id is the same as missing."""
    for tag in tags:
        if tag.id == tag_id:
            return tag
    raise Http404("Tag not found.")


def _saved_toast(old: str, new: str) -> str:
    if old != new:
        return f"Renamed “{old}” to “{new}”."
    return f"Label “{new}” updated."


def _deleted_toast(name: str, count: int) -> str:
    if count == 0:
        return f"Deleted “{name}”."
    noun = "card" if count == 1 else "cards"
    return f"Deleted “{name}” from {count} {noun}."


def _render_labels(
    request: HttpRequest,
    task: TaskDetail,
    tags: list[TagSummary],
    card: TaskCard,
    board_name: str,
    *,
    mode: str,
    status: int = 200,
    saved: bool = False,
    refresh: bool = False,
    toast: str = "",
    error: str = "",
    name: str = "",
    color: str = "",
    editing: TagSummary | None = None,
    return_focus: str = "label-search",
) -> HttpResponse:
    """The popover (or the delete confirm). A write also swaps the open
    card's labels and the board card. Rename and delete ask the board to
    refresh every card that shows the label."""
    if not _is_htmx(request) and request.method == "POST":
        if toast:
            messages.success(request, toast)
        elif error:
            messages.error(request, error)
        return redirect(card_page_path(current_workspace_id(request), task))
    shown = _shown_color(color, editing.color if editing is not None else PALETTE[0])
    context = {
        "task": task,
        "card": card,
        "tags": tags,
        "board_name": board_name,
        "selected": {item.id for item in task.tags},
        "mode": mode,
        "saved": saved,
        "toast": toast,
        "error": error,
        "name": name,
        "color": shown,
        "color_label": PALETTE_LABELS[shown],
        "editing": editing,
        "return_focus": return_focus,
        "palette": list(PALETTE_LABELS.items()),
    }
    template = "tasks/_label_confirm.html" if mode == "confirm" else "tasks/_labels_response.html"
    response = render(request, template, context, status=status)
    if refresh:
        response["HX-Trigger"] = "labels-changed"
    return response


@require_http_methods(["GET", "POST"])
def labels_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """GET: the board's labels for this card. POST: create one and attach it."""
    if request.method == "POST":
        return _create_label(request, task_id)
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    del workspace_id
    return _render_labels(request, task, tags, card, board_name, mode="list")


def _create_label(request: HttpRequest, task_id: int) -> HttpResponse:
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    form = LabelForm(request.POST)
    form.is_valid()
    name = form.cleaned_data["name"]
    color = form.cleaned_data["color"]
    actor = current_actor(request)
    fallback = next_palette_color([tag.color for tag in tags])
    # The new label is attached to this card. Refuse before create_tag so a
    # full card does not keep a label that was never linked.
    if len(task.tags) >= MAX_TAGS_PER_TASK:
        return _render_labels(
            request,
            task,
            tags,
            card,
            board_name,
            mode="create",
            status=422,
            error=_LABEL_ERRORS["task_tag_limit"],
            name=name,
            color=_shown_color(color, fallback),
            return_focus="label-name",
        )
    try:
        created = create_tag.execute(workspace_id, task.board_id, name, color, actor=actor)
    except _LABEL_FIELD_ERRORS as exc:
        return _render_labels(
            request,
            task,
            tags,
            card,
            board_name,
            mode="create",
            status=422,
            error=_label_error(exc),
            name=name,
            color=_shown_color(color, fallback),
            return_focus="label-name",
        )
    try:
        add_tag.execute(workspace_id, task.id, created.id, actor=actor)
    except TaskTagLimit as exc:
        # A concurrent attach filled the card after the check above. Drop the
        # label this call just created so the board does not keep an orphan.
        delete_tag.execute(workspace_id, created.id, actor=actor)
        return _render_labels(
            request,
            task,
            tags,
            card,
            board_name,
            mode="create",
            status=422,
            error=_label_error(exc),
            name=created.name,
            color=created.color,
            return_focus="label-name",
        )
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    return _render_labels(
        request,
        task,
        tags,
        card,
        board_name,
        mode="list",
        saved=True,
        toast=f"Created “{created.name}” and added it to this card.",
        return_focus=f"label-check-{created.id}",
    )


@require_GET
def label_new_view(request: HttpRequest, task_id: int) -> HttpResponse:
    """The create form. The colour starts at the first the board is not using."""
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    del workspace_id
    return _render_labels(
        request,
        task,
        tags,
        card,
        board_name,
        mode="create",
        name=request.GET.get("name", ""),
        color=next_palette_color([tag.color for tag in tags]),
        return_focus="label-name",
    )


@require_GET
def label_edit_view(request: HttpRequest, task_id: int, tag_id: int) -> HttpResponse:
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    del workspace_id
    tag = _tag_or_404(tags, tag_id)
    return _render_labels(
        request,
        task,
        tags,
        card,
        board_name,
        mode="edit",
        name=tag.name,
        color=tag.color,
        editing=tag,
        return_focus="label-name",
    )


@require_POST
def label_update_view(request: HttpRequest, task_id: int, tag_id: int) -> HttpResponse:
    """Rename and/or recolour. Applies to every card because they share the row."""
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    tag = _tag_or_404(tags, tag_id)
    form = LabelForm(request.POST)
    form.is_valid()
    name = form.cleaned_data["name"]
    color = form.cleaned_data["color"]
    try:
        updated = update_tag.execute(
            workspace_id, tag.id, name, color, actor=current_actor(request)
        )
    except _LABEL_FIELD_ERRORS as exc:
        return _render_labels(
            request,
            task,
            tags,
            card,
            board_name,
            mode="edit",
            status=422,
            error=_label_error(exc),
            name=name,
            color=_shown_color(color, tag.color),
            editing=tag,
            return_focus="label-name",
        )
    except TagNotFound as exc:
        raise Http404(str(exc)) from exc
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    return _render_labels(
        request,
        task,
        tags,
        card,
        board_name,
        mode="list",
        saved=True,
        refresh=True,
        toast=_saved_toast(tag.name, updated.name),
        return_focus=f"label-check-{updated.id}",
    )


@require_POST
def label_toggle_view(request: HttpRequest, task_id: int, tag_id: int) -> HttpResponse:
    """Attach or detach one label of this card's board."""
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    tag = _tag_or_404(tags, tag_id)
    form = LabelToggleForm(request.POST)
    form.is_valid()
    actor = current_actor(request)
    try:
        if form.cleaned_data["attached"]:
            add_tag.execute(workspace_id, task.id, tag.id, actor=actor)
            toast = f"Added “{tag.name}”."
        else:
            remove_tag.execute(workspace_id, task.id, tag.id, actor=actor)
            toast = f"Removed “{tag.name}”."
    except TaskTagLimit as exc:
        return _render_labels(
            request,
            task,
            tags,
            card,
            board_name,
            mode="list",
            status=422,
            error=_label_error(exc),
            return_focus=f"label-check-{tag.id}",
        )
    except (TagNotOnBoard, TaskNotFound) as exc:
        raise Http404(str(exc)) from exc
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    focus = "labels-rail" if not task.tags else f"label-check-{tag.id}"
    return _render_labels(
        request,
        task,
        tags,
        card,
        board_name,
        mode="list",
        saved=True,
        toast=toast,
        return_focus=focus,
    )


@require_http_methods(["GET", "POST"])
def label_delete_view(request: HttpRequest, task_id: int, tag_id: int) -> HttpResponse:
    """GET asks, naming how many cards carry it. POST removes it from all of them."""
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    tag = _tag_or_404(tags, tag_id)
    if request.method == "GET":
        return _render_labels(request, task, tags, card, board_name, mode="confirm", editing=tag)
    try:
        deleted = delete_tag.execute(workspace_id, tag.id, actor=current_actor(request))
    except TagNotFound as exc:
        raise Http404(str(exc)) from exc
    workspace_id, task, tags, card, board_name = _label_state(request, task_id)
    focus = "labels-rail" if not task.tags else "label-search"
    return _render_labels(
        request,
        task,
        tags,
        card,
        board_name,
        mode="list",
        saved=True,
        refresh=True,
        toast=_deleted_toast(tag.name, deleted.removed_from_tasks),
        return_focus=focus,
    )


# K284: anyone with the URL reads the board's version, no session; its key
# is the credential. never_cache sends no-store on every answer (200, 404,
# 429). Every failure is the same bare 404, so the URL tells nothing about
# the board.
@login_not_required
@never_cache
@require_GET
def watch_version_view(request: HttpRequest, board_id: int, watch_key: str) -> HttpResponse:
    """The board's public version URL: `{"version", "attention_version"}`, the
    same values as the MCP get_board_version, for a script that wakes an
    agent when the board changes, or only when a person or an integration acted on it."""
    forwarded = request.META.get(settings.CLIENT_IP_HEADER, "") if settings.CLIENT_IP_HEADER else ""
    ip = client_ip(forwarded, request.META.get("REMOTE_ADDR", ""))
    try:
        version = get_watched_version.execute(board_id, watch_key, ip)
    except BoardNotFound:
        return JsonResponse({"error": "Not found."}, status=404)
    except TooManyWatches as limited:
        response = JsonResponse({"error": str(limited)}, status=429)
        response["Retry-After"] = str(limited.retry_after)
        return response
    return JsonResponse(
        {"version": version.version, "attention_version": version.attention_version}
    )


@require_safe
def reports_view(request: HttpRequest) -> HttpResponse:
    """The Reports page (K400.2): the work report of the boards the person
    reports on, by person, by board or, for one board, by column (K407.2),
    over 7, 30 or 90 days. Every member reports, each on their own scope
    (get_work_report, K410); 403 only for someone who left the workspace
    meanwhile; 404 for a `board` out of that scope, as for one that does
    not exist."""
    days, grouping, board_id = ReportForm(request.GET).query()
    viewer = current_viewer(request)
    try:
        # The time in each column only for the board "By column" shows.
        report = get_work_report.execute(viewer, days, with_stages=False)
        columns_of = None
        if grouping == Grouping.COLUMNS and (board_id or report.boards):
            chosen = board_id or report.boards[0].id
            columns_of = get_work_report.execute(viewer, days, chosen).boards[0]
    except ReportsNotAllowed as exc:
        return render(request, "tasks/reports_forbidden.html", {"message": str(exc)}, status=403)
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    page = report_page(report, Grouping(grouping), columns_of)
    return render(request, "tasks/reports.html", {"page": page, "days_choices": REPORT_DAYS})


# K434: one file, MCP's limit, and room for the multipart envelope.
MAX_LINK_UPLOAD_REQUEST_BYTES = MCP_MAX_BYTES + 64 * 1024
NO_FILE_FIELD = "Send the file as the form field 'file': curl -F file=@<path> <url>."
# What an upload link's refusals answer, the first match wins; any other
# attachment error (the file's name) is a 400.
_UPLOAD_STATUSES: tuple[tuple[type[Exception], int], ...] = (
    (UploadLinkNotFound, 404),
    (TaskNotFound, 404),
    (AgentNotFound, 404),
    (UploadLinkExpired, 410),
    (UploadLinkUsed, 409),
    (AgentArchived, 409),
    (ActingAgentOnAnotherBoard, 409),
    (BoardArchived, 409),
    (FileTooLarge, 413),
    (FileTypeNotAllowed, 415),
    (AttachmentsNotConfigured, 503),
)


def _upload_error(exc: Exception) -> JsonResponse:
    status = next((code for kind, code in _UPLOAD_STATUSES if isinstance(exc, kind)), 400)
    return JsonResponse({"error": str(exc)}, status=status)


def _uploaded_json(attachment: AttachmentInfo) -> dict[str, object]:
    return {
        "id": str(attachment.id),
        "task_id": attachment.task_id,
        "filename": attachment.filename,
        "content_type": attachment.content_type,
        "size": attachment.size,
        "sha256": attachment.sha256,
        "url": attachment.path,
        "markdown": attachment.markdown,
    }


# CSRF-exempt because the caller is an agent's shell (curl), not a browser
# session: no cookie is read, and the request is authenticated by the
# upload link's token alone, which only create_upload_link issues (an HMAC
# under SECRET_KEY, one use, 10 minutes; domain/upload_links.py). An
# unknown token answers 404 before anything is stored (CLAUDE.md, "Obvious
# security").
@csrf_exempt
@login_not_required
@require_POST
def upload_view(request: HttpRequest, token: str) -> HttpResponse:
    """`POST /upload/<token>` (K434): the one file an upload link takes, as
    the multipart field `file`, attached through add_attachment's rules.
    201 with the attachment; every refusal is JSON `{"error": ...}` an
    agent reads in its shell: 404 link or task not found, 410 expired,
    409 already used (or the agent or board changed), 413, 415, 400, 503."""
    too_large = JsonResponse({"error": str(FileTooLarge(MCP_MAX_BYTES))}, status=413)
    if _upload_too_large(request, MAX_LINK_UPLOAD_REQUEST_BYTES):
        return too_large
    upload = request.FILES.get("file")
    if upload is None:
        return JsonResponse({"error": NO_FILE_FIELD}, status=400)
    if (upload.size or 0) > MCP_MAX_BYTES:  # before reading it
        return too_large
    try:
        attachment = upload_with_link.execute(token, upload.name or "", upload.read())
    except (TaskError, AgentError, BoardArchived) as exc:
        return _upload_error(exc)
    return JsonResponse({"attachment": _uploaded_json(attachment)}, status=201)
