class IntegrationError(Exception):
    """Base class for every integrations domain error."""


class InvalidIntegrationName(IntegrationError):
    pass


class IntegrationNameAlreadyTaken(IntegrationError):
    def __init__(self) -> None:
        super().__init__("An integration with this name already exists on this board.")


class IntegrationNotFound(IntegrationError):
    """No such integration in the caller's workspace: one of another
    workspace reads alike."""

    def __init__(self, integration_id: int) -> None:
        super().__init__(
            f"integration_id {integration_id} is not an integration of your workspace "
            "(list_integrations)."
        )


class UnknownPreset(IntegrationError):
    pass


class InvalidGroupedDone(IntegrationError):
    pass


class InvalidActionRules(IntegrationError):
    """Action rules that are not `{value: action}` for the preset."""


class ClosingColumnIsDestination(IntegrationError):
    """`close` moving the group's task into the column new tasks go to
    would leave it open: reopen and "Group by" could never tell."""

    def __init__(self) -> None:
        super().__init__(
            "The closing column must not be the column new tasks go to: pick another "
            "column, or none for the board's last one."
        )


class InvalidTemplate(IntegrationError):
    """A mapping template that cannot be rendered; nothing was saved."""


class InvalidSamplePayload(IntegrationError):
    pass


class EmptyIntegrationEdit(IntegrationError):
    def __init__(self) -> None:
        super().__init__("Give at least one field to change.")


class AssigneeOnAnotherBoard(IntegrationError):
    """The agent an integration assigns its tasks to must work on the
    integration's board, as assign_task requires."""

    def __init__(self) -> None:
        super().__init__("Pick an agent of the integration's board to assign its tasks to.")


class InvalidIntegrationSecret(IntegrationError):
    pass


class InvalidVerification(IntegrationError):
    def __init__(self) -> None:
        super().__init__("Verification must be hmac or token.")


class DeliveryRefused(IntegrationError):
    """A delivery the endpoint turns away (ADR-002): nothing is applied.
    The message is ours, never text from the request."""


class HookNotFound(DeliveryRefused):
    def __init__(self) -> None:
        super().__init__("No integration at this URL.")


class HookOff(DeliveryRefused):
    def __init__(self) -> None:
        super().__init__("This integration is off or has no secret yet.")


class DeliveryTooLarge(DeliveryRefused):
    def __init__(self) -> None:
        super().__init__("The body must be at most 256 KB.")


class DeliveryNotJson(DeliveryRefused):
    def __init__(self) -> None:
        super().__init__("Send a JSON object or array as application/json.")


class TooManyDeliveries(DeliveryRefused):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many deliveries in the last minute; retry later.")
        self.retry_after = retry_after


class SignatureMismatch(DeliveryRefused):
    def __init__(self) -> None:
        super().__init__("Signature does not match.")


class DeliveryNotFound(IntegrationError):
    """The worker's delivery is gone (swept): its job is discarded."""


class InvalidForm(IntegrationError):
    """A public form (K135) that cannot be shown: nothing was saved."""


class InvalidFormAnswers(IntegrationError):
    """Answers a public form does not take, each field's problem in
    `errors` ({field: message}; the extras by their label), for the page to
    show next to each field (K135.2)."""

    def __init__(self, errors: dict[str, str]) -> None:
        listed = "; ".join(f"{field}: {message}" for field, message in errors.items())
        super().__init__(f"Check the answers: {listed}")
        self.errors = errors


class NotAForm(IntegrationError):
    """A form setting given for an integration that is not a public form."""

    def __init__(self) -> None:
        super().__init__("Only a public form (preset form) has a form to edit.")


class FormMappingIsFixed(IntegrationError):
    """A public form's answers always make the task the same way (K135):
    its templates and assignee are not edited."""

    def __init__(self) -> None:
        super().__init__(
            "A public form's mapping is fixed and its tasks are never assigned: edit `form` "
            "instead of templates or the assignee."
        )


class FormTakesNoSecret(IntegrationError):
    """A public form is sent from Symban's own page, not signed by a
    provider (K135): it has no secret to set."""

    def __init__(self) -> None:
        super().__init__("A public form has no secret: it is sent from Symban's own page.")


class FormRefused(IntegrationError):
    """A public form's sending turned away (K135.2, ADR-003): nothing is
    recorded. The message is ours, shown on the page."""


class FormNotFound(FormRefused):
    def __init__(self) -> None:
        super().__init__("Form not found.")


class FormClosed(FormRefused):
    def __init__(self) -> None:
        super().__init__("This form is closed.")


class FormNotReady(FormRefused):
    """This instance has no Turnstile keys: the form takes nothing."""

    def __init__(self) -> None:
        super().__init__("This form is not taking requests yet.")


class FormTooLarge(FormRefused):
    def __init__(self) -> None:
        super().__init__("The request is too large.")


class FormFromAnotherSite(FormRefused):
    """The POST's Origin is not this site: not sent from the form's page."""

    def __init__(self) -> None:
        super().__init__("This request did not come from the form's page.")


class TooManySendings(FormRefused):
    def __init__(self) -> None:
        super().__init__("Too many requests. Wait a few minutes and send it again.")


class FormPageExpired(FormRefused):
    """The page's submission token is too old, or not one we signed."""

    def __init__(self) -> None:
        super().__init__(
            "This page was open for a long time. Check your answers and send it again."
        )


class SpamCheckFailed(FormRefused):
    def __init__(self) -> None:
        super().__init__("We could not tell you are not a bot. Try the check again.")


class SpamCheckUnavailable(FormRefused):
    """Cloudflare could not answer in time: the sending fails closed."""

    def __init__(self) -> None:
        super().__init__("Something went wrong on our side. Your answers are kept: try again.")


class RateLimitUnavailable(IntegrationError):
    """The rate limit's cache (Redis) cannot be reached."""


class InvalidEmailSettings(IntegrationError):
    """An email integration's settings (K136) that cannot be saved."""


class InvalidInboundEmail(DeliveryRefused):
    """A signed `email.received` event whose metadata is not what Resend
    documents: nothing is recorded."""

    def __init__(self) -> None:
        super().__init__("The email event is malformed.")


class NotAnEmailIntegration(IntegrationError):
    """Email settings given for an integration that is not one (K136)."""

    def __init__(self) -> None:
        super().__init__("Only an email integration (preset email) has email settings.")


class NoSenderToAllow(IntegrationError):
    """ "Allow sender" names a delivery of this integration that was not
    turned away for its sender, or is gone (swept after 7 days, K136.3)."""

    def __init__(self) -> None:
        super().__init__("This delivery was not turned away for its sender.")


class EmailMappingIsFixed(IntegrationError):
    """An email always makes its task the same way (K136): its templates
    and assignee are not edited."""

    def __init__(self) -> None:
        super().__init__(
            "An email integration's mapping is fixed and its tasks are never assigned: edit "
            "`email` instead of templates or the assignee."
        )


class EmailTakesNoSecret(IntegrationError):
    """An email integration's credential is its address (K136): it has no
    secret to set."""

    def __init__(self) -> None:
        super().__init__("An email integration has no secret: it gets an address instead.")


class EmailReceivingOff(DeliveryRefused):
    """This deployment has no Resend Inbound variables (K136): the email
    webhook takes nothing."""

    def __init__(self) -> None:
        super().__init__("Receiving email is off.")


class EmailUnreadable(IntegrationError):
    """Resend did not give the worker an email or its attachment (K136.2).
    `transient`: worth a retry (unreachable, timeout, 5xx, 429); otherwise
    Resend refused it and a retry would be refused again. The message is
    ours (status and a bounded category), never Resend's text."""

    def __init__(self, status: int | None, name: str, *, transient: bool) -> None:
        if status is None:
            message = f"Resend could not be reached: {name}."
        else:
            message = f"Resend answered {status}{f' {name}' if name else ''}."
        super().__init__(message)
        self.status = status
        self.transient = transient


class InvalidActionPath(IntegrationError):
    """Generic JSON's event field (K326.4) that is not a payload path, or
    one on a preset that reads its action elsewhere."""


class MoveColumnGone(IntegrationError):
    """A move rule's column was removed from the board (K326.4)."""

    def __init__(self) -> None:
        super().__init__("The rule's column no longer exists.")
