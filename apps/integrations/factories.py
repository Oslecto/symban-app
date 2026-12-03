import factory

from apps.boards.factories import ColumnFactory
from apps.integrations.domain.email import DEFAULT_EMAIL, email_json
from apps.integrations.domain.entities import PRESET_MAPPINGS, Preset
from apps.integrations.domain.public_form import DEFAULT_FORM, form_json
from apps.integrations.models import Integration, IntegrationDelivery


class IntegrationFactory(factory.django.DjangoModelFactory[Integration]):
    """An integration whose destination is a fresh column of a fresh board;
    pass `column` to put it on an existing board."""

    class Meta:
        model = Integration

    column = factory.SubFactory(ColumnFactory)
    board = factory.LazyAttribute(lambda integration: integration.column.board)
    name = factory.Sequence(lambda n: f"Integration {n}")
    preset = "generic_json"
    public_id = factory.Sequence(lambda n: f"ig_test{n:012d}")
    title_template = "{title}"
    description_template = "{description}"


class FormIntegrationFactory(IntegrationFactory):
    """A public form (K135) with the default form, as create_integration
    makes it."""

    preset = "form"
    title_template = "{subject}"
    description_template = "{details}"
    form = factory.LazyFunction(lambda: form_json(DEFAULT_FORM))


class EmailIntegrationFactory(IntegrationFactory):
    """An email integration (K136) as create_integration makes it: no
    address yet ("Needs address"); pass `address_token` to give it one."""

    preset = "email"
    title_template = "{subject}"
    description_template = "{text}"
    email = factory.LazyFunction(lambda: email_json(DEFAULT_EMAIL))


class SignupsIntegrationFactory(IntegrationFactory):
    """This instance's sign-ups (K321) with the preset's mapping, as
    create_integration makes it."""

    preset = "signups"
    title_template = PRESET_MAPPINGS[Preset.SIGNUPS].title_template
    description_template = PRESET_MAPPINGS[Preset.SIGNUPS].description_template


class IntegrationDeliveryFactory(factory.django.DjangoModelFactory[IntegrationDelivery]):
    """An accepted delivery waiting for the worker."""

    class Meta:
        model = IntegrationDelivery

    integration = factory.SubFactory(IntegrationFactory)
    key = factory.Sequence(lambda n: f"delivery-{n}")
    status = "received"
    extracted = factory.LazyFunction(
        lambda: {"title": "Disk full", "description": "On db-1", "group": ""}
    )
