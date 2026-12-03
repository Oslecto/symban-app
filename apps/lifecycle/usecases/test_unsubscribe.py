from collections.abc import Callable

import pytest

from apps.lifecycle._owner_helpers import an_owner
from apps.lifecycle.domain.exceptions import InvalidUnsubscribeToken
from apps.lifecycle.gateways import unsubscribe_gateway
from apps.lifecycle.usecases import undo_unsubscribe, unsubscribe

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


def test_unsubscribes_the_person_the_token_names() -> None:
    person, other = an_owner(), an_owner()

    unsubscribe.execute(unsubscribe_gateway.token_for(person.pk))

    assert (unsubscribe_gateway.opted_out(person.pk), unsubscribe_gateway.opted_out(other.pk)) == (
        True,
        False,
    )


def test_idempotent_unsubscribing_twice_is_one_opt_out() -> None:
    person = an_owner()
    token = unsubscribe_gateway.token_for(person.pk)

    unsubscribe.execute(token)
    unsubscribe.execute(token)
    undo_unsubscribe.execute(token)

    assert unsubscribe_gateway.opted_out(person.pk) is False


def test_undo_subscribes_again_and_is_idempotent() -> None:
    person = an_owner()
    token = unsubscribe_gateway.token_for(person.pk)
    unsubscribe.execute(token)

    undo_unsubscribe.execute(token)
    undo_unsubscribe.execute(token)

    assert unsubscribe_gateway.opted_out(person.pk) is False


@pytest.mark.parametrize("execute", [unsubscribe.execute, undo_unsubscribe.execute])
def test_refuses_a_token_it_did_not_sign(execute: Callable[[str], None]) -> None:
    with pytest.raises(InvalidUnsubscribeToken):
        execute("forged")


def test_refuses_the_token_of_a_deleted_person() -> None:
    person = an_owner()
    token = unsubscribe_gateway.token_for(person.pk)
    person.delete()

    with pytest.raises(InvalidUnsubscribeToken):
        unsubscribe.execute(token)
