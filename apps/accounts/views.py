"""Password reset pages (K117): Django's own views for the token, the
one-time link and SetPasswordForm (with AUTH_PASSWORD_VALIDATORS); the
request goes to our use case, so the email leaves through the queue.

UI-only on purpose (ADR-001, "Password reset"). Every page is public
(Django's reset views are @login_not_required) and 404 while this
deployment cannot send email.
"""

import unicodedata
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.password_validation import password_validators_help_texts
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseBase,
    HttpResponseRedirect,
)
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.vary import vary_on_headers

from apps.accounts.domain.durations import duration_text
from apps.accounts.domain.exceptions import (
    BlankCurrentPassword,
    ConfirmationQuotaExceeded,
    ConfirmLinkUnusable,
    CurrentPasswordIncorrect,
    EmailAddressUnavailable,
    EmailNotConfigured,
    EmailNotSent,
    EmailRejected,
    EmailUnchanged,
    InvalidLoginEmail,
    InvalidPersonName,
    NoPendingEmailChange,
    PasswordAttemptsExceeded,
    PasswordChangeRefused,
)
from apps.accounts.domain.notifications import NotificationPreferences
from apps.accounts.domain.passwords import CONFIRM_PASSWORD, CURRENT_PASSWORD, NEW_PASSWORD
from apps.accounts.forms import (
    AccountPasswordForm,
    AccountPhotoForm,
    EmailChangeForm,
    NameForm,
    NotificationPreferencesForm,
    PasswordResetRequestForm,
)
from apps.accounts.usecases import (
    account_photo,
    cancel_email_change,
    change_account_photo,
    change_password,
    confirm_email_change,
    notification_preferences,
    password_reset_available,
    pending_email_change,
    remove_account_photo,
    rename_account,
    request_email_change,
    request_password_reset,
    resend_email_change,
    set_notification_preferences,
)
from apps.agents.domain.exceptions import AvatarsNotConfigured, ImageError
from apps.agents.domain.images import check_image_size
from core.people import person_from_user
from core.workspace import current_workspace_id


# Django marks its reset views @login_not_required on their dispatch; this
# dispatch comes first in the MRO, so it needs the mark too.
@method_decorator(login_not_required, name="dispatch")
class _ResetPage(View):
    """404 while reset is off: no page promises an email that never comes.
    Gives every page how long a link lasts (PASSWORD_RESET_TIMEOUT)."""

    # Any: Django's view signature (URL kwargs).
    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        if not password_reset_available.execute():
            raise Http404("Password reset is off.")
        return super().dispatch(request, *args, **kwargs)

    # Any: Django's context, values of any type.
    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context: dict[str, Any] = super().get_context_data(**kwargs)  # type: ignore[misc]  # TemplateView/FormView, next in the MRO, define it
        context["valid_for"] = duration_text(settings.PASSWORD_RESET_TIMEOUT)
        return context


class PasswordResetRequestView(_ResetPage, auth_views.PasswordResetView):
    form_class = PasswordResetRequestForm  # type: ignore[assignment]  # our email-only form, not PasswordResetForm
    template_name = "accounts/password_reset_form.html"
    success_url = reverse_lazy("accounts:password_reset_done")

    def form_valid(self, form: PasswordResetRequestForm) -> HttpResponse:  # type: ignore[override]  # our form type
        request_password_reset.execute(form.cleaned_data["email"])
        return HttpResponseRedirect(self.get_success_url())


class PasswordResetDoneView(_ResetPage, auth_views.PasswordResetDoneView):
    template_name = "accounts/password_reset_done.html"


class PasswordResetConfirmView(_ResetPage, auth_views.PasswordResetConfirmView):
    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("accounts:password_reset_complete")

    # Any: Django's context, values of any type.
    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        # From the configured validators, so the help never drifts from them.
        context["password_help"] = password_validators_help_texts()
        return context


class PasswordResetCompleteView(_ResetPage, auth_views.PasswordResetCompleteView):
    template_name = "accounts/password_reset_complete.html"


def _is_htmx(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


def _display_name(request: HttpRequest) -> str:
    """Login is required, so the person exists."""
    person = person_from_user(request.user)
    assert person is not None
    return person.display_name


# Any: template context values of any type.
def _account_page(
    request: HttpRequest, context: dict[str, Any], *, status: int = 200
) -> HttpResponse:
    """The whole Account page, with every section's own state."""
    context["notifications"] = notification_preferences.execute(_user_id(request))
    return render(request, "accounts/account.html", context, status=status)


@require_GET
def account_view(request: HttpRequest) -> HttpResponse:
    return _account_page(
        request,
        {
            "name": _display_name(request),
            "pending_email": pending_email_change.execute(_user_id(request)),
        },
    )


@require_POST
@vary_on_headers("HX-Request")
def rename_view(request: HttpRequest) -> HttpResponse:
    form = NameForm(request.POST)
    form.is_valid()  # Always valid: the rules are the use case's.
    typed = str(form.cleaned_data["name"])
    # Login is required, so this is the signed-in person. Their id, never
    # one from the form.
    person = person_from_user(request.user)
    assert person is not None
    try:
        user = rename_account.execute(person.id, typed)
    except InvalidPersonName as exc:
        return _rename_error(request, typed, str(exc))
    request.user = user
    if _is_htmx(request):
        return render(
            request, "accounts/_name_saved.html", {"name": user.first_name, "saved": True}
        )
    messages.success(request, "Your name was updated.")
    return redirect("accounts:account")


def _rename_error(request: HttpRequest, typed: str, error: str) -> HttpResponse:
    context = {
        "name": typed,
        "error": error,
        "pending_email": pending_email_change.execute(_user_id(request)),
    }
    if _is_htmx(request):
        return render(request, "accounts/_profile.html", context, status=422)
    return _account_page(request, context, status=422)


# Posted names, read only after AccountPasswordForm.is_valid().
_PASSWORD_KEYS = {
    "old_password": CURRENT_PASSWORD,
    "new_password1": NEW_PASSWORD,
    "new_password2": CONFIRM_PASSWORD,
}

PASSWORD_UPDATED = "Your password was updated. Other devices were signed out."  # pragma: allowlist secret (a flash message)

# A check blew up on the input itself (not a wrong password, not the
# database). The message quotes nothing the person typed.
_PASSWORD_UNUSABLE = "This password can't be used."


def _password_errors_from_form(form: AccountPasswordForm) -> dict[str, list[str]]:
    errors: dict[str, list[str]] = {}
    for name, key in _PASSWORD_KEYS.items():
        messages_for_field = [str(item) for item in form.errors.get(name, [])]
        if messages_for_field:
            errors[key] = messages_for_field
    return errors


def _password_errors_from_refusal(exc: PasswordChangeRefused) -> dict[str, list[str]]:
    errors: dict[str, list[str]] = {}
    for item in exc.errors:
        errors.setdefault(item.field, []).append(item.message)
    return errors


def _password_response(
    request: HttpRequest, errors: dict[str, list[str]], *, status: int
) -> HttpResponse:
    context: dict[str, object] = {"password_errors": errors, "password_saved": False}
    if _is_htmx(request):
        return render(request, "accounts/_password.html", context, status=status)
    context["name"] = _display_name(request)
    context["pending_email"] = pending_email_change.execute(_user_id(request))
    return _account_page(request, context, status=status)


def _password_saved(request: HttpRequest) -> HttpResponse:
    if _is_htmx(request):
        return render(
            request,
            "accounts/_password_saved.html",
            {"password_errors": {}, "password_saved": True},
        )
    messages.success(request, PASSWORD_UPDATED)
    return redirect("accounts:account")


# Every POST value is a password or the CSRF token. __ALL__ on the locals
# so a renamed copy (form, the three cleaned values) is masked too.
@sensitive_post_parameters()
@sensitive_variables()
@never_cache
@require_POST
@vary_on_headers("HX-Request")
def password_view(request: HttpRequest) -> HttpResponse:
    form = AccountPasswordForm(request.POST)
    try:
        accepted = form.is_valid()
    except (UnicodeError, ValueError):
        return _password_response(request, {CURRENT_PASSWORD: [_PASSWORD_UNUSABLE]}, status=422)
    if not accepted:
        return _password_response(request, _password_errors_from_form(form), status=422)
    # Login is required, so this is the signed-in person. Their id, never
    # one from the form. The three keys exist only because the form is valid.
    person = person_from_user(request.user)
    assert person is not None
    current_password = form.cleaned_data["old_password"]
    new_password = form.cleaned_data["new_password1"]
    confirm_password = form.cleaned_data["new_password2"]
    try:
        user = change_password.execute(person.id, current_password, new_password, confirm_password)
    except PasswordChangeRefused as exc:
        return _password_response(request, _password_errors_from_refusal(exc), status=422)
    # The new hash signs every other session out on its next request. This
    # one keeps the hash that matches, so the person stays signed in here.
    update_session_auth_hash(request, user)
    request.user = user
    return _password_saved(request)


def _user_id(request: HttpRequest) -> int:
    """Login is required on these pages, so the person exists. Their id,
    never one from the form or the URL."""
    person = person_from_user(request.user)
    assert person is not None
    return person.id


# The confirmation token, moved off the URL on the first visit (as an
# invitation does): the result page then has no token in the address bar,
# a Referer, or an error report.
EMAIL_CHANGE_TOKEN = "accounts.email_change_token"
_TOKEN_MAX = 128
_SEND_FAILED = "We couldn't send the confirmation email. Try again."
_EMAIL_ERRORS = (InvalidLoginEmail, EmailUnchanged, EmailAddressUnavailable)
_PASSWORD_ERRORS = (BlankCurrentPassword, CurrentPasswordIncorrect, PasswordAttemptsExceeded)
_DELIVERY_ERRORS = (EmailNotConfigured, EmailNotSent, EmailRejected)


def _echo_email(value: str) -> str:
    """The address to show back in the field. A control character or a value
    past the column length is dropped instead of written into the page."""
    if len(value) > 254 or any(unicodedata.category(ch).startswith("C") for ch in value):
        return ""
    return value


def _email_response(
    request: HttpRequest,
    *,
    pending_email: str | None = None,
    new_email: str = "",
    email_error: str = "",
    password_error: str = "",
    toast: str = "",
    status: int = 200,
) -> HttpResponse:
    context = {
        "name": _display_name(request),
        "pending_email": pending_email,
        "new_email": new_email,
        "email_error": email_error,
        "password_error": password_error,
        "toast": toast,
    }
    if _is_htmx(request):
        return render(request, "accounts/_email_response.html", context, status=status)
    if status != 200:
        return _account_page(request, context, status=status)
    if toast:
        messages.success(request, toast)
    return redirect("accounts:account")


def _email_form_invalid(request: HttpRequest, form: EmailChangeForm) -> HttpResponse:
    # Format before the password. Neither message quotes the posted value.
    if "new_email" in form.errors:
        return _email_response(request, email_error=str(form.errors["new_email"][0]), status=422)
    if "current_password" in form.errors:
        return _email_response(
            request, password_error=str(form.errors["current_password"][0]), status=422
        )
    return _email_response(request, email_error="Enter a valid email address.", status=422)


def _submit_email_change(request: HttpRequest, user_id: int, form: EmailChangeForm) -> HttpResponse:
    new_email = str(form.cleaned_data["new_email"])
    password = str(form.cleaned_data["current_password"])
    typed = _echo_email(new_email)
    try:
        result = request_email_change.execute(user_id, new_email, password)
    except _EMAIL_ERRORS as exc:
        return _email_response(request, email_error=str(exc), new_email=typed, status=422)
    except _PASSWORD_ERRORS as exc:
        return _email_response(request, password_error=str(exc), new_email=typed, status=422)
    except ConfirmationQuotaExceeded as exc:
        return _email_response(request, email_error=str(exc), new_email=typed, status=422)
    except _DELIVERY_ERRORS:
        return _email_response(request, email_error=_SEND_FAILED, new_email=typed, status=422)
    toast = f"Confirmation sent to {result.email}." if result.sent else ""
    return _email_response(request, pending_email=result.email, toast=toast)


@sensitive_post_parameters("current_password")
@sensitive_variables()
@vary_on_headers("HX-Request")
@require_POST
def request_email_change_view(request: HttpRequest) -> HttpResponse:
    form = EmailChangeForm(request.POST)
    if not form.is_valid():
        return _email_form_invalid(request, form)
    return _submit_email_change(request, _user_id(request), form)


@sensitive_variables()
@vary_on_headers("HX-Request")
@require_POST
def resend_email_change_view(request: HttpRequest) -> HttpResponse:
    user_id = _user_id(request)
    try:
        email = resend_email_change.execute(user_id)
    except NoPendingEmailChange:
        return _email_response(request)
    except ConfirmationQuotaExceeded as exc:
        return _email_response(
            request,
            pending_email=pending_email_change.execute(user_id),
            email_error=str(exc),
            status=422,
        )
    except _DELIVERY_ERRORS:
        return _email_response(
            request,
            pending_email=pending_email_change.execute(user_id),
            email_error=_SEND_FAILED,
            status=422,
        )
    return _email_response(
        request,
        pending_email=email,
        toast=f"We sent a new link to {email}. Earlier links no longer work.",
    )


@vary_on_headers("HX-Request")
@require_POST
def cancel_email_change_view(request: HttpRequest) -> HttpResponse:
    cancelled = cancel_email_change.execute(_user_id(request))
    toast = ""
    if cancelled:
        toast = (
            f"Email change cancelled. You still sign in with {getattr(request.user, 'email', '')}."
        )
    return _email_response(request, toast=toast)


@login_not_required
@sensitive_variables()
@never_cache
@require_GET
def email_change_link_view(request: HttpRequest, token: str) -> HttpResponse:
    if len(token) <= _TOKEN_MAX and not any(
        unicodedata.category(character).startswith("C") for character in token
    ):
        request.session[EMAIL_CHANGE_TOKEN] = token
    else:
        request.session.pop(EMAIL_CHANGE_TOKEN, None)
    return redirect("accounts:email_change_confirm")


@login_not_required
@sensitive_variables()
@never_cache
@require_GET
def email_change_confirm_view(request: HttpRequest) -> HttpResponse:
    token = str(request.session.get(EMAIL_CHANGE_TOKEN, ""))
    if not token:
        return _email_change_result(request, None)
    try:
        new_email = confirm_email_change.execute(token)
    except ConfirmLinkUnusable:
        request.session.pop(EMAIL_CHANGE_TOKEN, None)
        return _email_change_result(request, None)
    request.session.pop(EMAIL_CHANGE_TOKEN, None)
    return _email_change_result(request, new_email)


def _email_change_result(request: HttpRequest, new_email: str | None) -> HttpResponse:
    return render(request, "accounts/email_change_result.html", {"new_email": new_email})


def _photos_on(request: HttpRequest) -> None:
    """404 while this deployment has nowhere to keep photos: the page hides
    the field then (K219.3)."""
    if not account_photo.execute(_user_id(request)).enabled:
        raise Http404("Photos are off.")


@require_POST
def photo_view(request: HttpRequest) -> HttpResponse:
    """Upload the signed-in person's photo (K219.3), never anyone else's:
    their id, never one from the form."""
    _photos_on(request)
    form = AccountPhotoForm(request.POST, request.FILES)
    if not form.is_valid():
        return _photo_error(request, str(form.errors["photo"][0]))
    upload = form.cleaned_data["photo"]
    try:
        # Before reading it: a file over the limit is never loaded.
        check_image_size(upload.size)
        change_account_photo.execute(
            current_workspace_id(request), _user_id(request), upload.read()
        )
    except AvatarsNotConfigured as exc:
        raise Http404("Photos are off.") from exc
    except ImageError as exc:
        return _photo_error(request, str(exc))
    messages.success(request, "Your photo was updated.")
    return redirect("accounts:account")


@require_POST
def remove_photo_view(request: HttpRequest) -> HttpResponse:
    _photos_on(request)
    remove_account_photo.execute(current_workspace_id(request), _user_id(request))
    messages.success(request, "Your photo was removed.")
    return redirect("accounts:account")


def _photo_error(request: HttpRequest, error: str) -> HttpResponse:
    context = {
        "name": _display_name(request),
        "pending_email": pending_email_change.execute(_user_id(request)),
        "photo_error": error,
    }
    return _account_page(request, context, status=422)


@vary_on_headers("HX-Request")
@require_POST
def notifications_view(request: HttpRequest) -> HttpResponse:
    """Save the signed-in person's own notification choice (K232.1): their
    id, never one from the form. The page script asks the browser for
    permission first and posts both values, so a bad post is not a person's
    typing to show back: 400."""
    form = NotificationPreferencesForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Send browser and sound as 0 or 1.")
    saved = set_notification_preferences.execute(
        current_workspace_id(request),
        _user_id(request),
        NotificationPreferences(
            browser=form.cleaned_data["browser"], sound=form.cleaned_data["sound"]
        ),
    )
    if _is_htmx(request):
        return render(request, "accounts/_notifications_saved.html", {"notifications": saved})
    return redirect(reverse("accounts:account") + "#notifications")
