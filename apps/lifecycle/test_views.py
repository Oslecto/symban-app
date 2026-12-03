import pytest
from django.test import Client
from django.urls import reverse

from apps.lifecycle._owner_helpers import an_owner
from apps.lifecycle.gateways import unsubscribe_gateway
from apps.lifecycle.models import EmailOptOut

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


def opted_out(person_id: int) -> bool:
    return EmailOptOut.objects.filter(person_id=person_id).exists()


def unsubscribe_url(token: str) -> str:
    return reverse("lifecycle:unsubscribe", args=[token])


def test_the_link_unsubscribes_in_one_click_with_no_session(client: Client) -> None:
    person = an_owner()
    token = unsubscribe_gateway.token_for(person.pk)

    response = client.get(unsubscribe_url(token))

    assert response.status_code == 200
    assert "You're unsubscribed" in response.text
    assert reverse("lifecycle:undo_unsubscribe", args=[token]) in response.text
    assert person.email not in response.text
    assert opted_out(person.pk) is True


def test_idempotent_clicking_twice_keeps_one_opt_out(client: Client) -> None:
    person = an_owner()
    token = unsubscribe_gateway.token_for(person.pk)

    client.get(unsubscribe_url(token))
    client.get(unsubscribe_url(token))

    assert EmailOptOut.objects.filter(person=person).count() == 1


def test_one_click_post_from_a_mail_client_needs_no_csrf_token() -> None:
    # RFC 8058: the client POSTs List-Unsubscribe=One-Click to the header's URL.
    person = an_owner()
    client = Client(enforce_csrf_checks=True)

    response = client.post(
        unsubscribe_url(unsubscribe_gateway.token_for(person.pk)),
        {"List-Unsubscribe": "One-Click"},
    )

    assert response.status_code == 200
    assert opted_out(person.pk) is True


def test_undo_subscribes_again(client: Client) -> None:
    person = an_owner()
    token = unsubscribe_gateway.token_for(person.pk)
    client.get(unsubscribe_url(token))

    response = client.post(reverse("lifecycle:undo_unsubscribe", args=[token]))

    assert response.status_code == 200
    assert "You're subscribed again" in response.text
    assert opted_out(person.pk) is False


def test_undo_is_a_post_only(client: Client) -> None:
    person = an_owner()
    token = unsubscribe_gateway.token_for(person.pk)
    client.get(unsubscribe_url(token))

    response = client.get(reverse("lifecycle:undo_unsubscribe", args=[token]))

    assert response.status_code == 405
    assert opted_out(person.pk) is True


@pytest.mark.parametrize("token", ["not-a-token", "1:forged:signature"])
def test_a_token_we_did_not_sign_is_a_plain_404(client: Client, token: str) -> None:
    an_owner()

    assert client.get(unsubscribe_url(token)).status_code == 404
    assert client.post(reverse("lifecycle:undo_unsubscribe", args=[token])).status_code == 404
    assert EmailOptOut.objects.count() == 0


def test_a_deleted_persons_link_is_a_404(client: Client) -> None:
    person = an_owner()
    token = unsubscribe_gateway.token_for(person.pk)
    person.delete()

    assert client.get(unsubscribe_url(token)).status_code == 404
