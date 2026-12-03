import time
from datetime import timedelta
from unittest import mock

import pytest
from django.core import signing

from apps.integrations.domain.exceptions import FormPageExpired
from apps.integrations.gateways import form_token_gateway


@pytest.mark.unit
class TestFormToken:
    def test_reads_back_the_nonce_it_signed(self) -> None:
        token = form_token_gateway.issue("ig_form")

        nonce = form_token_gateway.read(token, "ig_form")

        assert len(nonce) >= 20
        assert form_token_gateway.read(token, "ig_form") == nonce

    def test_each_page_gets_its_own_nonce(self) -> None:
        first = form_token_gateway.read(form_token_gateway.issue("ig_form"), "ig_form")
        second = form_token_gateway.read(form_token_gateway.issue("ig_form"), "ig_form")

        assert first != second

    def test_a_token_of_another_form_is_refused(self) -> None:
        token = form_token_gateway.issue("ig_other")

        with pytest.raises(FormPageExpired):
            form_token_gateway.read(token, "ig_form")

    @pytest.mark.parametrize("token", ["", "garbage", "a:b:c"])
    def test_a_token_we_did_not_sign_is_refused(self, token: str) -> None:
        with pytest.raises(FormPageExpired):
            form_token_gateway.read(token, "ig_form")

    def test_a_tampered_token_is_refused(self) -> None:
        token = form_token_gateway.issue("ig_form")

        with pytest.raises(FormPageExpired):
            form_token_gateway.read(token[:-2] + "xx", "ig_form")

    @pytest.mark.parametrize(
        "data", [["ig_form"], {"form": "ig_form"}, {"form": "ig_form", "nonce": ""}]
    )
    def test_a_signed_value_of_another_shape_is_refused(self, data: object) -> None:
        token = signing.dumps(data, salt="apps.integrations.public_form")

        with pytest.raises(FormPageExpired):
            form_token_gateway.read(token, "ig_form")

    def test_a_page_open_under_two_hours_still_sends(self) -> None:
        token = form_token_gateway.issue("ig_form")

        with _later(timedelta(hours=1, minutes=59)):
            assert form_token_gateway.read(token, "ig_form")

    def test_a_page_open_over_two_hours_has_expired(self) -> None:
        token = form_token_gateway.issue("ig_form")

        with _later(timedelta(hours=2, seconds=1)), pytest.raises(FormPageExpired):
            form_token_gateway.read(token, "ig_form")


def _later(delta: timedelta) -> "mock._patch[mock.Mock]":
    """The signer's clock moved forward (time is what we fake, CLAUDE.md)."""
    return mock.patch(
        "django.core.signing.time.time", return_value=time.time() + delta.total_seconds()
    )
