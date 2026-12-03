class AgentError(Exception):
    """Base class for every agents domain error."""


class InvalidAgentName(AgentError):
    pass


class InvalidAgentColor(AgentError):
    pass


class AgentNameAlreadyTaken(AgentError):
    """Agent names are unique per board, ignoring case (K57.3)."""

    def __init__(self) -> None:
        super().__init__("An agent with this name already exists on this board.")


class AgentNeedsABoard(AgentError):
    """An agent belongs to a board (K57), and the workspace has none yet."""

    def __init__(self) -> None:
        super().__init__("Create a board first: an agent belongs to a board.")


class AgentNotFound(AgentError):
    """No agent with that id in this workspace."""

    def __init__(self) -> None:
        super().__init__("Agent not found.")


class InvalidToken(AgentError):
    """Unknown or revoked MCP token, agent or workspace. One message for all,
    so a caller cannot probe which tokens once existed, or of which kind.
    """

    def __init__(self) -> None:
        super().__init__("Invalid or revoked token.")


class InvalidEventId(AgentError):
    pass


class InvalidWebhookUrl(AgentError):
    pass


class WebhookHostNotAllowed(InvalidWebhookUrl):
    """The webhook host is, or resolves to, a loopback, private, link-local or
    otherwise non-public address: POSTing there would let a workspace member
    reach kanban.ia's own network (SSRF)."""

    def __init__(self) -> None:
        super().__init__(
            "Webhook URL must point to a public host; "
            "local, private and link-local addresses are refused."
        )


class WebhookHostUnresolvable(InvalidWebhookUrl):
    def __init__(self) -> None:
        super().__init__("Webhook host could not be resolved; check the URL.")


class InvalidWebhookAuthorization(AgentError):
    """The Authorization value cannot be sent as a header. The message never
    quotes the value: it is a credential."""


class CredentialsNeedAPerson(AgentError):
    """Only a person issues, rotates or revokes an MCP credential (ADR-001,
    Exceptions)."""

    def __init__(self) -> None:
        super().__init__("Only a person can manage MCP credentials.")


class InvalidTokenLabel(AgentError):
    """The label of a workspace token breaks a rule. The message never quotes
    it, so an error page cannot echo what was typed."""


class WorkspaceTokenNotFound(AgentError):
    """No active workspace token with that id in this workspace: unknown,
    another workspace's, or already revoked or rotated."""

    def __init__(self) -> None:
        super().__init__("This workspace token no longer exists; it may have been revoked.")


class ActingAgentOnAnotherBoard(AgentError):
    """A write on a board, its columns, its tasks, its playbook or its
    agents' roles acts as an agent of that board (K57.4): an agent follows
    its own board's playbook. The message says where to find the right one."""

    def __init__(self, agent_id: int, agent_board: str, agent_board_id: int, board_id: int):
        super().__init__(
            f'as_agent {agent_id} belongs to board "{agent_board}" (board_id={agent_board_id}), '
            f"not to board_id={board_id}, where this write acts. Act as an agent of "
            f"that board (list_agents with board_id={board_id})."
        )


class ActingIntegrationOnAnotherBoard(AgentError):
    """An integration acts only on its own board (ADR-002, K134.2): the
    board its deliveries create tasks on."""

    def __init__(self, name: str, integration_board_id: int, board_id: int):
        super().__init__(
            f'Integration "{name}" belongs to board_id={integration_board_id}, '
            f"not to board_id={board_id}."
        )


class EmptyAgentEdit(AgentError):
    """An edit names no name, color or image: nothing to change."""

    def __init__(self) -> None:
        super().__init__("Give a name, a color or an image.")


class AgentArchived(AgentError):
    """An archived agent cannot act (as_agent), be assigned or be edited
    until it is restored (K109)."""

    def __init__(self, agent_id: int) -> None:
        super().__init__(
            f"Agent {agent_id} is archived: it cannot act, be assigned or be edited. "
            "Restore it first (unarchive_agent, or Restore on the agents page)."
        )


class AgentCannotArchiveItself(AgentError):
    """Retiring an agent is someone else's decision, person or agent, and
    the agent would lose its access in the middle of the call (K109)."""

    def __init__(self) -> None:
        super().__init__("An agent cannot archive itself: ask a person or another agent.")


class AgentManagesWorkspaceWebhook(AgentError):
    """The workspace webhook's manager cannot be archived: its wake-ups
    would go to an agent that no longer acts (K109)."""

    def __init__(self) -> None:
        super().__init__("This agent manages the workspace webhook. Choose another manager first.")


class ImageError(AgentError):
    """An image refused for a profile picture (K219). Its message is what
    the person or agent who sent it reads."""


class UnsupportedImageType(ImageError):
    def __init__(self) -> None:
        super().__init__("Use a PNG, JPEG or WebP image.")


class ImageTooLarge(ImageError):
    def __init__(self, megabytes: float, limit_megabytes: int) -> None:
        super().__init__(f"This image is {megabytes:.1f} MB. The limit is {limit_megabytes} MB.")


class UnreadableImage(ImageError):
    def __init__(self) -> None:
        super().__init__("This file is not an image we can read.")


class ImageTooManyPixels(ImageError):
    """Over 40 megapixels: decoding it could exhaust memory (a decompression
    bomb). The message names a size people picture more easily."""

    def __init__(self) -> None:
        # \u00d7: the multiplication sign of the Design's message (K219),
        # escaped so it cannot pass for a letter x (ruff RUF001).
        super().__init__("This image is too large. Use one under 6000 \u00d7 6000 px.")


class AvatarNotFound(AgentError):
    """No profile image with that id in the caller's workspace."""

    def __init__(self) -> None:
        super().__init__("Image not found.")


class AvatarsNotConfigured(AgentError):
    """This deployment has no storage for files (the "attachments" alias)."""

    def __init__(self) -> None:
        super().__init__("Images are not configured on this server.")


class EventIdUsedByAnotherAction(AgentError):
    """The agent sent an event_id it already spent on another action (K431).
    A replay answers only the action that spent the id: answering another
    one would return the wrong result, or silently skip the change. Not
    transient: retrying with the same id can never succeed."""

    def __init__(self, event_id: str, first_action: str) -> None:
        super().__init__(
            f'event_id "{event_id}" was already used for a different action ({first_action}); '
            "send this action with a new event_id."
        )
