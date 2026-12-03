from collections.abc import Collection, Iterator
from collections.abc import Mapping as MappingOf
from contextlib import contextmanager
from datetime import datetime

from django.db import IntegrityError, transaction
from django.db.models import OuterRef, Subquery

from apps.integrations.domain.edits import IntegrationSettings
from apps.integrations.domain.email import EmailSettings, email_json, parse_email
from apps.integrations.domain.entities import GroupedDone, Mapping, Preset, Verification
from apps.integrations.domain.exceptions import IntegrationNameAlreadyTaken, IntegrationNotFound
from apps.integrations.domain.public_form import PublicForm, form_json, parse_form
from apps.integrations.domain.rules import Rule, parse_action_rules, rules_json
from apps.integrations.models import Integration, IntegrationDelivery

# The unique-name rule (Integration.Meta): its violation is a taken name;
# any other integrity error is a bug and propagates.
_NAME_CONSTRAINT = "unique_integration_name_ci_per_board"
_RELATED = ("board", "column", "assignee_agent", "close_column")
# A subquery, not an aggregate: GROUP BY would drop Meta.ordering.
_newest_delivery_time = IntegrationDelivery.objects.filter(integration=OuterRef("pk")).values(
    "created_at"
)[:1]


def create_integration(
    *,
    board_id: int,
    column_id: int,
    name: str,
    preset: Preset,
    public_id: str,
    mapping: Mapping,
    action_rules: MappingOf[str, Rule],
    form: PublicForm | None = None,
    email: EmailSettings | None = None,
) -> Integration:
    """Insert an integration. Raises IntegrationNameAlreadyTaken; the
    savepoint keeps an outer transaction usable afterwards."""
    with _name_taken_as_domain_error():
        integration = Integration.objects.create(
            board_id=board_id,
            column_id=column_id,
            name=name,
            preset=preset.value,
            public_id=public_id,
            title_template=mapping.title_template,
            description_template=mapping.description_template,
            group_by_template=mapping.group_by_template,
            action_rules=rules_json(action_rules),
            form=_form_json(form),
            email=_email_json(email),
        )
    return integration


def update_integration(integration_id: int, settings: IntegrationSettings) -> None:
    """Store every editable value. Raises IntegrationNameAlreadyTaken."""
    with _name_taken_as_domain_error():
        Integration.objects.filter(pk=integration_id).update(
            name=settings.name,
            column_id=settings.column_id,
            title_template=settings.mapping.title_template,
            description_template=settings.mapping.description_template,
            group_by_template=settings.mapping.group_by_template,
            assignee_agent_id=settings.assignee_agent_id,
            on_grouped_done=settings.on_grouped_done.value,
            action_rules=rules_json(settings.action_rules),
            action_path=settings.action_path,
            close_column_id=settings.close_column_id,
            form=_form_json(settings.form),
            email=_email_json(settings.email),
        )


def set_enabled(integration_id: int, enabled: bool) -> None:
    Integration.objects.filter(pk=integration_id).update(enabled=enabled)


def lock_integration(workspace_id: int, integration_id: int) -> Integration:
    """The integration, row-locked until the transaction ends. One of
    another workspace reads like a missing one: IntegrationNotFound."""
    found = (
        Integration.objects.select_for_update()
        .filter(pk=integration_id, board__workspace_id=workspace_id)
        .first()
    )
    if found is None:
        raise IntegrationNotFound(integration_id)
    return found


def find_by_public_id(public_id: str) -> Integration | None:
    """The integration a delivery URL names, in any workspace: the URL is
    all a provider has."""
    return Integration.objects.select_related("board").filter(public_id=public_id).first()


def lock_for_delivery(integration_id: int) -> Integration:
    """The integration and its board, both row-locked until the
    transaction ends: deliveries of one integration apply one at a time, so
    two of a group never both create its task, and a delivery applied while
    its board is being archived waits for the archive, then reads the board
    as committed (K157.5): it never adds a task to an archived board."""
    return (
        Integration.objects.select_related("board")
        .select_for_update(of=("self", "board"))
        .get(pk=integration_id)
    )


def set_hmac_secret(integration_id: int, secret: str, at: datetime) -> None:
    Integration.objects.filter(pk=integration_id).update(
        verification=Verification.HMAC.value, secret=secret, token_hash="", secret_set_at=at
    )


def set_token_hash(integration_id: int, token_hash: str, at: datetime) -> None:
    Integration.objects.filter(pk=integration_id).update(
        verification=Verification.TOKEN.value, secret="", token_hash=token_hash, secret_set_at=at
    )


def find_integration(integration_id: int) -> Integration | None:
    """The integration by id alone, None when there is none: for checks
    that already know it acts in the caller's workspace (an actor)."""
    return Integration.objects.filter(pk=integration_id).first()


def get_integration(workspace_id: int, integration_id: int) -> Integration:
    """With its board, column and assignee. Raises IntegrationNotFound, also
    for one of another workspace."""
    found = (
        Integration.objects.select_related(*_RELATED)
        .filter(pk=integration_id, board__workspace_id=workspace_id)
        .first()
    )
    if found is None:
        raise IntegrationNotFound(integration_id)
    return found


def list_integrations(
    workspace_id: int, board_id: int | None = None, *, within: Collection[int] | None = None
) -> list[Integration]:
    """The workspace's integrations, by board then name; one board's with
    `board_id`. Each carries `last_delivery_at`, None before its first."""
    found = (
        Integration.objects.select_related(*_RELATED)
        .filter(board__workspace_id=workspace_id)
        .annotate(last_delivery_at=Subquery(_newest_delivery_time))
    )
    if board_id is not None:
        found = found.filter(board_id=board_id)
    if within is not None:
        found = found.filter(board_id__in=within)
    return list(found)


def set_address_token(integration_id: int, token: str) -> None:
    """Give an email integration its address, or a new one: the old one
    stops working at once (K136, "Change address")."""
    Integration.objects.filter(pk=integration_id).update(address_token=token)


def find_by_address_tokens(tokens: list[str]) -> list[Integration]:
    """The email integrations whose address has one of `tokens`, in any
    workspace: the address is all a sender has."""
    return list(
        Integration.objects.select_related("board").filter(
            preset=Preset.EMAIL.value, address_token__in=tokens
        )
    )


def email_of(integration: Integration) -> EmailSettings | None:
    """An email integration's settings (K136); None for every other preset."""
    return parse_email(integration.email) if integration.preset == Preset.EMAIL else None


def settings_of(integration: Integration) -> IntegrationSettings:
    return IntegrationSettings(
        name=integration.name,
        column_id=integration.column_id,
        mapping=mapping_of(integration),
        assignee_agent_id=integration.assignee_agent_id,
        on_grouped_done=GroupedDone(integration.on_grouped_done),
        action_rules=action_rules_of(integration),
        action_path=integration.action_path,
        close_column_id=integration.close_column_id,
        form=form_of(integration),
        email=email_of(integration),
    )


def form_of(integration: Integration) -> PublicForm | None:
    """A public form's form (K135); None for every other preset."""
    return parse_form(integration.form) if integration.preset == Preset.FORM else None


def action_rules_of(integration: Integration) -> dict[str, Rule]:
    return parse_action_rules(integration.action_rules)


def mapping_of(integration: Integration) -> Mapping:
    return Mapping(
        integration.title_template,
        integration.description_template,
        integration.group_by_template,
    )


def count_column_integrations(column_id: int) -> int:
    return Integration.objects.filter(column_id=column_id).count()


def move_column_integrations(column_id: int, target_column_id: int) -> None:
    """Point the integrations of a column being removed at another column of
    the same board."""
    Integration.objects.filter(column_id=column_id).update(column_id=target_column_id)


def _form_json(form: PublicForm | None) -> dict[str, object]:
    return {} if form is None else form_json(form)


def _email_json(email: EmailSettings | None) -> dict[str, object]:
    return {} if email is None else email_json(email)


@contextmanager
def _name_taken_as_domain_error() -> Iterator[None]:
    try:
        with transaction.atomic():
            yield
    except IntegrityError as exc:
        if _NAME_CONSTRAINT not in str(exc):
            raise
        raise IntegrationNameAlreadyTaken() from exc
