"""The unsubscribe link of the lifecycle emails (K322.3). Public: the
person has no session, the signed token in the URL is the proof (the same
footing as a password reset link)."""

from django.contrib.auth.decorators import login_not_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from apps.lifecycle.domain.exceptions import InvalidUnsubscribeToken
from apps.lifecycle.usecases import undo_unsubscribe, unsubscribe


# csrf_exempt: a mail client's one-click POST (RFC 8058, List-Unsubscribe-Post)
# carries no CSRF token. The signed token in the URL authenticates it, and
# all it can do is opt its own person out, which Undo reverses.
@login_not_required
@csrf_exempt
@require_http_methods(["GET", "POST"])
def unsubscribe_view(request: HttpRequest, token: str) -> HttpResponse:
    """GET (the link in the email) and POST (the mail client's button)
    both unsubscribe at once: one click, no confirmation step."""
    try:
        unsubscribe.execute(token)
    except InvalidUnsubscribeToken as exc:
        raise Http404 from exc
    if request.method == "POST":
        return HttpResponse("You're unsubscribed.", content_type="text/plain")
    return render(request, "lifecycle/unsubscribed.html", {"token": token})


@login_not_required
@require_POST
def undo_unsubscribe_view(request: HttpRequest, token: str) -> HttpResponse:
    try:
        undo_unsubscribe.execute(token)
    except InvalidUnsubscribeToken as exc:
        raise Http404 from exc
    return render(request, "lifecycle/resubscribed.html", {"token": token})
