import pytest

from apps.agents.domain.entities import AgentColor
from apps.agents.forms import PALETTE_CHOICES, WebhookForm, WorkspaceWebhookForm


@pytest.mark.unit
def test_offers_every_palette_key_with_a_name() -> None:
    assert PALETTE_CHOICES == [
        ("orange", "Orange"),
        ("blue", "Blue"),
        ("violet", "Violet"),
        ("green", "Green"),
        ("indigo", "Indigo"),
        ("olive", "Olive"),
        ("pink", "Pink"),
        ("slate", "Slate"),
    ]
    assert [key for key, _ in PALETTE_CHOICES] == [color.value for color in AgentColor]


@pytest.mark.unit
class TestWebhookForm:
    """The Authorization field is write-only: the form must tell "not sent"
    (keep the stored value) from "sent blank" (remove it)."""

    def _authorization(self, data: dict[str, str]) -> str | None:
        form = WebhookForm(data)
        assert form.is_valid()
        authorization: str | None = form.cleaned_data["webhook_authorization"]
        return authorization

    def test_a_post_without_the_field_keeps_the_stored_value(self) -> None:
        assert self._authorization({"webhook_url": "https://a.example/h"}) is None

    def test_a_blank_field_asks_to_remove_it(self) -> None:
        assert self._authorization({"webhook_url": "", "webhook_authorization": ""}) == ""

    def test_a_value_is_passed_on_untouched(self) -> None:
        data = {"webhook_url": "", "webhook_authorization": " Bearer abc "}

        assert self._authorization(data) == " Bearer abc "


@pytest.mark.unit
class TestWorkspaceWebhookForm:
    def test_reads_the_manager_and_keeps_the_write_only_authorization_rule(self) -> None:
        form = WorkspaceWebhookForm({"manager_agent_id": "7", "webhook_url": "https://a.example/h"})

        assert form.is_valid()
        assert form.cleaned_data["manager_agent_id"] == 7
        assert form.cleaned_data["webhook_authorization"] is None

    def test_no_manager_chosen_is_none(self) -> None:
        form = WorkspaceWebhookForm({"manager_agent_id": "", "webhook_url": ""})

        assert form.is_valid() and form.cleaned_data["manager_agent_id"] is None

    @pytest.mark.parametrize("manager", ["x", "1\x00", "9" * 40])
    def test_a_manager_that_is_not_a_number_is_a_form_error(self, manager: str) -> None:
        form = WorkspaceWebhookForm({"manager_agent_id": manager})

        assert not form.is_valid() and "manager_agent_id" in form.errors
