"""Friendly page URLs (K345): reading the id out of `<id>-<slug>` and sending
any other spelling of a page to the one apps/boards/domain/links.py builds.

The redirect is a view's job, after its access check: neither the
converter nor a middleware may answer with a name the person cannot see."""

from django.conf import settings
from django.http import HttpRequest, HttpResponsePermanentRedirect, HttpResponseRedirect
from django.http.response import HttpResponseRedirectBase
from django.utils.encoding import iri_to_uri


class SluggedIdConverter:
    """`12` or `12-anything`: the id identifies, the rest is decoration.
    Reversing gives the bare id, which the view then moves on."""

    regex = "[0-9]+(?:-[^/]*)?"

    def to_python(self, value: str) -> int:
        return int(value.partition("-")[0])

    def to_url(self, value: int) -> str:
        return str(value)


def public_url(path: str) -> str:
    """`path` on the public origin (K244): links that leave the app (MCP
    answers, webhooks, Open Graph) come from PUBLIC_BASE_URL, never from a
    request's Host."""
    return f"{settings.PUBLIC_BASE_URL}{path}"


def moved_to(
    request: HttpRequest, path: str, *, permanent: bool = True
) -> HttpResponseRedirectBase:
    """A redirect to `path` that keeps the query (a board's filters).
    `no-store`: a browser must not keep a redirect that names a board or a
    card, nor replay it to the next account signed in on it."""
    query = request.META.get("QUERY_STRING", "")
    target = f"{path}?{iri_to_uri(query)}" if query else path
    response = (HttpResponsePermanentRedirect if permanent else HttpResponseRedirect)(target)
    response["Cache-Control"] = "no-store"
    return response


def redirect_to_canonical(request: HttpRequest, path: str) -> HttpResponseRedirectBase | None:
    """None when the request is already at `path`; else a 301 there."""
    if request.path == path:
        return None
    return moved_to(request, path)
