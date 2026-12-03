"""Who an open approval request asks, as the signed-in person sees it
(K413): `{% if waiting|asks_someone_else:user.id %}`. The rule lives in
WaitingRequest (domain/cards.py); these only let templates pass the viewer."""

from django import template

from apps.tasks.domain.cards import WaitingRequest
from apps.workspaces.domain.people import first_name

register = template.Library()


@register.filter
def asks(waiting: WaitingRequest, person_id: int | None) -> bool:
    return waiting.asks(person_id)


@register.filter
def asks_someone_else(waiting: WaitingRequest, person_id: int | None) -> bool:
    return waiting.asks_someone_else(person_id)


register.filter("first_name", first_name)
