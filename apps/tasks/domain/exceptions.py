from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.rich_text import MentionRef


class TaskError(Exception):
    """Base class for every tasks domain error."""


class InvalidTaskTitle(TaskError):
    pass


class InvalidAgentStatus(TaskError):
    pass


class TaskNotFound(TaskError):
    """No task with that id on a board of this workspace."""

    def __init__(self) -> None:
        super().__init__("Task not found.")


class AssigneeNotInWorkspace(TaskError):
    def __init__(self) -> None:
        super().__init__("Only people and agents of this workspace can be assigned.")


class AssigneeHasNoAccess(TaskError):
    """A person of the workspace who does not open the task's board (K395):
    assigning them would point them at a card they cannot see."""

    def __init__(self, person_id: int) -> None:
        super().__init__(f"Person {person_id} has no access to this board.")


class AgentNotOnBoard(TaskError):
    """A list_tasks filter naming an agent that is not on the board (K176):
    another board's, another workspace's or a missing one."""

    def __init__(self, agent_id: int, board_id: int) -> None:
        super().__init__(f"Agent {agent_id} is not on board {board_id}.")


class PersonNotInWorkspace(TaskError):
    """A list_tasks filter naming a person who is not a member of the
    workspace (K203.4): an empty list would read as "nothing of theirs"."""

    def __init__(self, person_id: int) -> None:
        super().__init__(f"Person {person_id} is not in this workspace.")


class IntegrationNotAssignable(TaskError):
    """An integration only acts, from its deliveries (ADR-002, K134.2):
    nobody can hand it a task."""

    def __init__(self) -> None:
        super().__init__("An integration cannot be assigned.")


class ReplaceNeedsAgent(TaskError):
    """Replacing swaps a task's agents (K220): an agent never takes a
    person off a task without that person noticing."""

    def __init__(self) -> None:
        super().__init__("replace works with agent_id only; people are never replaced.")


class AssigneeOnAnotherBoard(TaskError):
    """An agent works on the board it belongs to (K57.3): it reads that
    board's playbook. The message says where to find the task's agents."""

    def __init__(self, agent_id: int, agent_board: str, task_board: str, task_board_id: int):
        super().__init__(
            f'agent_id {agent_id} belongs to board "{agent_board}", not to this '
            f'task\'s board "{task_board}" (list_agents with board_id={task_board_id}).'
        )


class OnlyAgentsHaveStatus(TaskError):
    def __init__(self) -> None:
        super().__init__("Only an agent can set its status on a task.")


class AgentNotAssigned(TaskError):
    """The calling agent is not assigned to the task (or the task does not
    exist): it may only set a status where it works.
    """

    def __init__(self) -> None:
        super().__init__("This agent is not assigned to the task.")


class InvalidTaskPosition(TaskError):
    pass


class InvalidApprovalRequest(TaskError):
    """A question or action label an agent sent that breaks the rules."""


class ApprovalRecipientNotAllowed(TaskError):
    """K413: a request asked of a person who could not answer it: not an
    active person of the workspace, or one who does not open the task's
    board."""

    def __init__(self, person_id: int) -> None:
        super().__init__(
            f"Cannot ask person {person_id}: ask an active person who opens this task's board"
            " (list_people), or leave to_person_id out to ask anyone."
        )


class OnlyAgentsRequestApproval(TaskError):
    def __init__(self) -> None:
        super().__init__("Only an agent can request approval on a task.")


class ApprovalRequestNotFound(TaskError):
    """No approval request with that id on a task of this workspace."""

    def __init__(self) -> None:
        super().__init__("Approval request not found.")


class InvalidApprovalAnswer(TaskError):
    """An approve note or reply text that breaks the rules."""


class ApprovalRequestSuperseded(TaskError):
    """The agent asked again on the task: only its newest request can be
    answered (K1.2)."""

    def __init__(self) -> None:
        super().__init__("This request was superseded by a newer one on the same task.")


class ApprovalRequestWithdrawn(TaskError):
    """The agent that asked was archived, which closed its open requests
    (K109): there is nobody left to act on the answer."""

    def __init__(self) -> None:
        super().__init__("This request was withdrawn: the agent that asked was archived.")


class CannotAnswerOwnRequest(TaskError):
    def __init__(self) -> None:
        super().__init__("An agent cannot answer its own approval request.")


class InvalidComment(TaskError):
    """A comment, or an agent's status message, that breaks the rules."""


class InvalidMention(TaskError):
    """A new mention of someone who cannot be mentioned there (K115)."""

    def __init__(self, ref: "MentionRef") -> None:
        super().__init__(
            f"Cannot mention {ref.kind}:{ref.id}: mention a person who opens this task's board"
            " or an active agent of it, as @[Name](person:ID) or @[Name](agent:ID)."
        )


class InvalidActivityLimit(TaskError):
    pass


class TaskArchived(TaskError):
    """An archived task (#20) has no place on the board to move it to."""

    def __init__(self) -> None:
        super().__init__("This task is archived. Restore it first.")


class ChecklistItemChanged(TaskError):
    """The description no longer has that checklist item with that text
    (K34): someone edited it since the caller read it. Nothing was written."""

    def __init__(self) -> None:
        super().__init__(
            "The description changed: that checklist item is not there with that text "
            "any more. Read the task again and retry with the current item."
        )


class InvalidTaskParent(TaskError):
    """A parent link that breaks the subtask rules (K54): one level deep,
    on the same board."""


class ParentNotFound(InvalidTaskParent):
    def __init__(self) -> None:
        super().__init__("Parent task not found.")


class TaskCannotBeItsOwnParent(InvalidTaskParent):
    def __init__(self) -> None:
        super().__init__("A task cannot be its own parent.")


class ParentOnAnotherBoard(InvalidTaskParent):
    def __init__(self) -> None:
        super().__init__("The parent must be a task of the same board.")


class ParentIsASubtask(InvalidTaskParent):
    def __init__(self) -> None:
        super().__init__(
            "That task is a subtask itself: subtasks go one level deep. Pick its parent instead."
        )


class TaskHasSubtasks(InvalidTaskParent):
    def __init__(self) -> None:
        super().__init__(
            "This task has subtasks, so it cannot be a subtask: subtasks go one level deep."
        )


class ParentArchived(InvalidTaskParent):
    """K54.2: an archived parent would hide its new subtask from its
    progress on the board and drag it along on restore."""

    def __init__(self) -> None:
        super().__init__("That task is archived: restore it before adding subtasks to it.")


class InvalidCursor(TaskError):
    """A list_tasks cursor that is malformed, or that another board or
    filter handed out (K69): the agent starts again without one."""

    def __init__(self) -> None:
        super().__init__("Invalid cursor.")


class InvalidWaitingQuery(TaskError):
    """list_waiting's answered arguments (K67): a since that is not an ISO
    8601 date, a cursor we did not issue, or both at once."""


class WaitingAgentNotFound(TaskError):
    """list_waiting's agent_id names no agent of the workspace (K67)."""

    def __init__(self, agent_id: int) -> None:
        super().__init__(f"agent_id {agent_id} is not an agent of your workspace (list_agents).")


class TaskKeyNotFound(TaskError):
    """No task with that key on the board (K68)."""

    def __init__(self, key: str, board_name: str) -> None:
        super().__init__(f'Task {key} not found on board "{board_name}".')


class AttachmentError(TaskError):
    """Base class for the attachment errors (K85)."""


class AttachmentNotFound(AttachmentError):
    """No attachment with that id on a task of this workspace, or it was
    removed: the same answer, so ids outside the workspace cannot be probed."""

    def __init__(self) -> None:
        super().__init__("Attachment not found.")


class FileTooLarge(AttachmentError):
    def __init__(self, limit: int) -> None:
        super().__init__(f"File too large (max {limit // (1024 * 1024)} MB).")


class FileTypeNotAllowed(AttachmentError):
    def __init__(self) -> None:
        super().__init__(
            "This file type is not allowed. Allowed: PNG, JPEG, GIF, WebP, PDF, ZIP, "
            "MP4, M4A, WebM, MP3, OGG, WAV, "
            "UTF-8 HTML named .html or .htm, "
            "and UTF-8 text named .txt, .log, .csv, .json or .md."
        )


class InvalidAttachmentName(AttachmentError):
    def __init__(self) -> None:
        super().__init__("The file needs a name.")


class AttachmentsNotConfigured(AttachmentError):
    """No storage for attachments in this deployment (production without the
    ATTACHMENTS_S3_* variables). Not transient: retrying fails the same way
    until someone configures it."""

    def __init__(self) -> None:
        super().__init__("Attachments are not configured on this server.")


class TagError(TaskError):
    """A tag rule. Where the design names an error key, that key is the message
    the MCP tool returns. The UI maps those keys to sentences later."""


class EmptyTagName(TagError):
    def __init__(self) -> None:
        super().__init__("empty_name")


class TagNameTooLong(TagError):
    def __init__(self) -> None:
        super().__init__("name_too_long")


class InvalidTagName(TagError):
    """A control or invisible character. Not a design key: the name would
    crash or spoof, and the UI has no field for it yet."""

    def __init__(self) -> None:
        super().__init__("Tag name cannot contain control or invisible characters.")


class InvalidTagColor(TagError):
    def __init__(self) -> None:
        super().__init__("invalid_color")


class DuplicateTagName(TagError):
    def __init__(self) -> None:
        super().__init__("duplicate_name")


class BoardTagLimit(TagError):
    def __init__(self) -> None:
        super().__init__("board_tag_limit")


class TaskTagLimit(TagError):
    def __init__(self) -> None:
        super().__init__("task_tag_limit")


class TagNotOnBoard(TagError):
    def __init__(self) -> None:
        super().__init__("tag_not_on_board")


class TagNotFound(TagError):
    def __init__(self) -> None:
        super().__init__("Tag not found.")


class TagChangeRequired(TagError):
    def __init__(self) -> None:
        super().__init__("Give a name, a color or both.")


class RangeNotSatisfiable(AttachmentError):
    """A Range header (K311) that is not one range of bytes inside the file."""

    def __init__(self, size: int) -> None:
        super().__init__(f"Range not satisfiable for {size} bytes.")
        self.size = size


class AttachmentRangeOutOfBounds(AttachmentError):
    """An attachment read from an offset past its last byte (K169)."""

    def __init__(self, offset: int, size: int) -> None:
        super().__init__(f"offset {offset} is past the end of the attachment ({size} bytes).")


class InvalidChunkLength(AttachmentError):
    """A piece of an attachment asked with a length outside 1 byte to 1 MB
    (K169); the tool's schema refuses it first, this is the domain's own check."""

    def __init__(self) -> None:
        super().__init__("'length' must be between 1 and 1048576.")


class InvalidTaskBatch(TaskError):
    """A batch of task ids (K177) that is empty, too long or repeats an id."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"Give 1 to {limit} distinct task ids.")


class TasksNotFound(TaskError):
    """Ids of a batch (K177) that are not tasks of this workspace, all of
    them at once, so the agent fixes the list in one go."""

    def __init__(self, task_ids: tuple[int, ...]) -> None:
        super().__init__(f"Tasks not found: {_ids(task_ids)}.")


class TasksOnSeveralBoards(TaskError):
    """A batch (K177) acts on one board, the one of the agent it acts as."""

    def __init__(self, ids_by_board: dict[int, tuple[int, ...]]) -> None:
        boards = "; ".join(f"board_id {board}: {_ids(ids)}" for board, ids in ids_by_board.items())
        super().__init__(f"Tasks of several boards ({boards}). Give tasks of one board.")


class TasksArchived(TaskError):
    """Archived tasks in a move batch (K177): like move_task, restore first."""

    def __init__(self, task_ids: tuple[int, ...]) -> None:
        super().__init__(f"Archived tasks: {_ids(task_ids)}. Restore them first.")


def _ids(task_ids: tuple[int, ...]) -> str:
    return ", ".join(str(task_id) for task_id in task_ids)


class InvalidTaskDependency(TaskError):
    """A dependency that breaks the K212 rules: on the same board, never the
    task itself, its own parent or a cycle, at most MAX_DEPENDENCIES."""


class DependencyNotFound(InvalidTaskDependency):
    def __init__(self) -> None:
        super().__init__("Dependency task not found.")


class TaskCannotDependOnItself(InvalidTaskDependency):
    def __init__(self) -> None:
        super().__init__("A task cannot depend on itself.")


class DependencyOnAnotherBoard(InvalidTaskDependency):
    def __init__(self) -> None:
        super().__init__("A dependency must be a task of the same board.")


class DependencyIsTheParent(InvalidTaskDependency):
    """The parent only reaches the last column after its subtasks: the
    subtask would wait forever."""

    def __init__(self) -> None:
        super().__init__(
            "A task cannot depend on its own parent: the parent only reaches the last "
            "column after its subtasks."
        )


class DependencyArchived(InvalidTaskDependency):
    """An archived task is out of the board's flow: depending on it would
    block until someone restores it."""

    def __init__(self, dependency_key: str) -> None:
        super().__init__(f"{dependency_key} is archived: restore it first, or pick another task.")


class DependencyCycle(InvalidTaskDependency):
    def __init__(self, dependency_key: str, task_key: str) -> None:
        super().__init__(
            f"{dependency_key} already depends on {task_key}, directly or through other "
            "tasks: that would be a cycle."
        )


class TooManyDependencies(InvalidTaskDependency):
    def __init__(self, limit: int) -> None:
        super().__init__(f"A task can depend on at most {limit} tasks.")


class TaskBlocked(TaskError):
    """A task with a dependency not yet done does not move right (K212.2):
    left and within its column stay free."""

    def __init__(self, task_key: str, waiting_keys: tuple[str, ...], done_column_name: str) -> None:
        keys = ", ".join(waiting_keys)
        many = len(waiting_keys) > 1
        super().__init__(
            f"{task_key} is blocked by {keys}. It can move right once {keys} "
            f"{'reach' if many else 'reaches'} {done_column_name}, or after the "
            f"{'dependencies are' if many else 'dependency is'} removed (set_task_dependencies)."
        )


class InvalidFieldValue(TaskError):
    """A card field value (K257) its field does not take: a key the board
    does not have or has archived, or a value of the wrong shape for the
    field's type. The whole call is refused; nothing is written."""


class InvalidFieldFilter(TaskError):
    """A card field filter (K276) list_tasks cannot run: a key the board
    does not have or has archived, a condition the field's type does not
    take, or a value of the wrong shape. Nothing is listed."""


class InvalidReportPeriod(TaskError):
    """A work report (K400) covers 7, 30 or 90 days, nothing else."""

    def __init__(self, days: int) -> None:
        super().__init__(f"A report covers 7, 30 or 90 days, not {days}.")


class ReportsNotAllowed(TaskError):
    """The work report is read by the workspace's people (K410): not by an
    agent token, a credential with no person behind it nor someone who left
    the workspace. Not a missing thing: a rule, so the MCP tool reports it
    as non-transient."""

    def __init__(self) -> None:
        super().__init__("Reports are for the workspace's people.")


class UploadLinkError(AttachmentError):
    """Base class for the upload link errors (K434): each one is answered
    with its own HTTP status by the upload view."""


class UploadLinkNotFound(UploadLinkError):
    """No link with that token. An unknown, malformed and forged token are
    the same answer, so tokens cannot be probed."""

    def __init__(self) -> None:
        super().__init__("Upload link not found.")


class UploadLinkExpired(UploadLinkError):
    def __init__(self) -> None:
        super().__init__("This upload link expired. Ask for a new one with create_upload_link.")


class UploadLinkUsed(UploadLinkError):
    """The link already made its attachment: one link, one file."""

    def __init__(self) -> None:
        super().__init__(
            "This upload link was already used. Ask for a new one with create_upload_link."
        )
