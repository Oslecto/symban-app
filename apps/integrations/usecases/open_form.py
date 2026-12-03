from dataclasses import dataclass

from apps.integrations.domain.form_sending import FormState
from apps.integrations.domain.public_form import PublicForm, parse_form
from apps.integrations.gateways import form_token_gateway
from apps.integrations.usecases._public_forms import find_form
from core.user_action import user_action


@dataclass(frozen=True)
class OpenedForm:
    """The page to show: the form, whether it takes requests, and the
    submission token its POST must carry (empty unless open)."""

    form: PublicForm
    state: FormState
    token: str


# Not a capability of a person or an agent: the public form's page itself
# (ADR-003), like the inbound webhook. UI-only marks it as having no MCP
# tool on purpose; the parity gate lists it. An agent creates tasks with
# create_task.
@user_action(ui_only=True)
def execute(public_id: str) -> OpenedForm:
    """The public form at `public_id` (K135.2), with a fresh submission
    token when it takes requests. Writes nothing. Raises FormNotFound."""
    integration, state = find_form(public_id)
    token = form_token_gateway.issue(public_id) if state is FormState.OPEN else ""
    return OpenedForm(parse_form(integration.form), state, token)
