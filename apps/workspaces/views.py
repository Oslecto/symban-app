"""The Members page (K141.1): the workspace's people and their roles.
Owners change roles and remove people; members read. Since K141.2 owners
also invite by email, resend and revoke, while invitations are on
(invitations_available), and since K141.3 the invited accept on the
emailed link's page. Thin adapters over the workspaces use cases;
changing, removing and inviting are UI-only (ADR-001, "Workspace
people"), reading the people is shared with the MCP `list_people` tool."""

from typing import TYPE_CHECKING

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.password_validation import password_validators_help_texts
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.http.request import split_domain_port
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.domain.email_change import normalize_login_email
from apps.accounts.domain.exceptions import InvalidLoginEmail
from apps.agents.usecases import list_keys_by_issuer
from apps.integrations.domain.exceptions import SpamCheckFailed, SpamCheckUnavailable
from apps.integrations.domain.form_sending import client_ip
from apps.workspaces.domain.acceptance import AcceptScreen
from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.exceptions import (
    AccountExists,
    AlreadyMember,
    BlankInviteEmail,
    CannotRemoveYourself,
    InvalidTeamName,
    InvitationNotFound,
    InvitationUnusable,
    LastOwner,
    MemberNotFound,
    NotAnOwner,
    NotInTeam,
    OnlyOwnersManageTeams,
    SignupLinkUnusable,
    TeamChangeNotAllowed,
    TeamHasBoards,
    TeamNameTaken,
    TeamNotFound,
    TooManyInvitations,
    TooManyInviteEmails,
    WorkspaceNotEmpty,
    WrongAccount,
)
from apps.workspaces.domain.invitations import InviteOutcome, group_invite_results
from apps.workspaces.domain.roles import Roster
from apps.workspaces.domain.signup import SIGNUP_LINK_LIFETIME, SignupInvitation, SignupRequest
from apps.workspaces.forms import (
    INVITATION_GONE,
    InviteForm,
    RoleForm,
    SignupEmailForm,
    SignupFinishForm,
    SignUpForm,
    TeamLeaderForm,
    TeamNameForm,
    TeamPersonForm,
)
from apps.workspaces.usecases import (
    accept_invitation,
    add_team_member,
    change_member_role,
    complete_signup,
    create_team,
    delete_team,
    get_current_workspace,
    get_teams_page,
    invitations_available,
    invite_person,
    list_invitations,
    list_member_teams,
    list_members,
    open_invitation,
    open_signup,
    remove_member,
    remove_team_member,
    rename_team,
    request_signup,
    resend_invitation,
    revoke_invitation,
    set_team_leader,
    sign_up_and_accept,
    signup_available,
)
from core import spam_check
from core.page_views import device_id_of, tracks_page_view
from core.people import person_from_user
from core.workspace import current_actor, current_workspace_id

if TYPE_CHECKING:
    from apps.workspaces.models import Workspace


def _roster(request: HttpRequest) -> tuple[Person, "Workspace", Roster]:
    person = person_from_user(request.user)
    assert person is not None  # behind LoginRequiredMiddleware
    workspace = get_current_workspace.execute(person)
    return person, workspace, Roster(tuple(list_members.execute(workspace.pk)))


@require_GET
def members_view(request: HttpRequest) -> HttpResponse:
    """The list (K420): each row leads to the person's page; owners invite
    in a dialog."""
    person, workspace, roster = _roster(request)
    invites_on = invitations_available.execute()
    teams = list_member_teams.execute(workspace.pk)
    return render(
        request,
        "workspaces/members.html",
        {
            "workspace": workspace,
            "roster": roster,
            "you_id": person.id,
            "can_manage": roster.is_owner(person.id),
            "invites_on": invites_on,
            "invite_form": InviteForm(),
            "invitations": list_invitations.execute(workspace.pk) if invites_on else [],
            # K398.5: each person with their teams, read only; changed on Teams.
            "member_rows": [(m, teams.get(m.person.id, ())) for m in roster.members],
        },
    )


@require_GET
def member_view(request: HttpRequest, person_id: int) -> HttpResponse:
    """A person's page (K420, K409.6): their role, their teams and, last,
    remove. Owners change and remove; everyone else reads."""
    you, workspace, roster = _roster(request)
    member = next((m for m in roster.members if m.person.id == person_id), None)
    if member is None:
        raise Http404("No such member in this workspace.")
    can_manage = roster.is_owner(you.id)
    # K143: only an owner's page carries the remove dialog, so only it reads
    # who created which access key.
    keys = list_keys_by_issuer.execute(workspace.pk) if can_manage else {}
    return render(
        request,
        "workspaces/member.html",
        {
            "workspace": workspace,
            "roster": roster,
            # Not "person": that is the signed-in person, whose account menu
            # the header draws (core.context_processors).
            "member": member,
            "you_id": you.id,
            "can_manage": can_manage,
            "teams": list_member_teams.execute(workspace.pk).get(person_id, ()),
            "keys": keys.get(person_id, []),
            "role_form": RoleForm(),
        },
    )


@require_POST
def change_role_view(request: HttpRequest, person_id: int) -> HttpResponse:
    form = RoleForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose Owner or Member.")
        return redirect("workspaces:member", person_id=person_id)
    try:
        member = change_member_role.execute(
            current_workspace_id(request),
            person_id,
            form.cleaned_data["role"],
            actor=current_actor(request),
        )
    except NotAnOwner as exc:
        raise PermissionDenied(str(exc)) from exc
    except MemberNotFound as exc:
        raise Http404(str(exc)) from exc
    except LastOwner as exc:
        messages.error(request, str(exc))
        return redirect("workspaces:member", person_id=person_id)
    messages.success(request, f"{member.person.display_name} is now {member.role.with_article}.")
    return redirect("workspaces:members")


@require_POST
def remove_member_view(request: HttpRequest, person_id: int) -> HttpResponse:
    try:
        person = remove_member.execute(
            current_workspace_id(request), person_id, actor=current_actor(request)
        )
    except NotAnOwner as exc:
        raise PermissionDenied(str(exc)) from exc
    except MemberNotFound as exc:
        raise Http404(str(exc)) from exc
    except (CannotRemoveYourself, LastOwner) as exc:
        messages.error(request, str(exc))
        return redirect("workspaces:member", person_id=person_id)
    messages.success(request, f"{person.display_name} was removed from the workspace.")
    return redirect("workspaces:members")


@require_GET
def teams_view(request: HttpRequest, team_id: int | None = None) -> HttpResponse:
    """The Teams page (K398.3; a list leading to a page per team since
    K421): without `team_id` the list, with it that team's page, its people
    and the boards of it the person opens. Changing teams is UI-only
    (ADR-001, Teams)."""
    try:
        page = get_teams_page.execute(
            current_workspace_id(request), current_actor(request).id, team_id
        )
    except TeamNotFound as exc:
        raise Http404(str(exc)) from exc
    template = "workspaces/teams.html" if team_id is None else "workspaces/team.html"
    return render(request, template, {"page": page})


def _to_team(team_id: int | None = None) -> HttpResponse:
    if team_id is None:
        return redirect("workspaces:teams")
    return redirect("workspaces:team", team_id=team_id)


@require_POST
def create_team_view(request: HttpRequest) -> HttpResponse:
    form = TeamNameForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Name the team.")
        return _to_team()
    try:
        team_id = create_team.execute(
            current_workspace_id(request), form.cleaned_data["name"], actor=current_actor(request)
        )
    except OnlyOwnersManageTeams as exc:
        raise PermissionDenied(str(exc)) from exc
    except (InvalidTeamName, TeamNameTaken) as exc:
        messages.error(request, str(exc))
        return _to_team()
    messages.success(request, "Team created.")
    return _to_team(team_id)


@require_POST
def rename_team_view(request: HttpRequest, team_id: int) -> HttpResponse:
    form = TeamNameForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Name the team.")
        return _to_team(team_id)
    try:
        rename_team.execute(
            current_workspace_id(request),
            team_id,
            form.cleaned_data["name"],
            actor=current_actor(request),
        )
    except OnlyOwnersManageTeams as exc:
        raise PermissionDenied(str(exc)) from exc
    except TeamNotFound as exc:
        raise Http404(str(exc)) from exc
    except (InvalidTeamName, TeamNameTaken) as exc:
        messages.error(request, str(exc))
    return _to_team(team_id)


@require_POST
def delete_team_view(request: HttpRequest, team_id: int) -> HttpResponse:
    try:
        name = delete_team.execute(
            current_workspace_id(request), team_id, actor=current_actor(request)
        )
    except OnlyOwnersManageTeams as exc:
        raise PermissionDenied(str(exc)) from exc
    except TeamNotFound as exc:
        raise Http404(str(exc)) from exc
    except TeamHasBoards as exc:
        messages.error(request, str(exc))
        return _to_team(team_id)
    messages.success(request, f"{name} was deleted.")
    return _to_team()


@require_POST
def add_team_member_view(request: HttpRequest, team_id: int) -> HttpResponse:
    form = TeamPersonForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose a person.")
        return _to_team(team_id)
    try:
        add_team_member.execute(
            current_workspace_id(request),
            team_id,
            form.cleaned_data["person_id"],
            actor=current_actor(request),
        )
    except TeamChangeNotAllowed as exc:
        raise PermissionDenied(str(exc)) from exc
    except TeamNotFound as exc:
        raise Http404(str(exc)) from exc
    except MemberNotFound as exc:
        messages.error(request, str(exc))
    return _to_team(team_id)


@require_POST
def remove_team_member_view(request: HttpRequest, team_id: int, person_id: int) -> HttpResponse:
    try:
        remove_team_member.execute(
            current_workspace_id(request), team_id, person_id, actor=current_actor(request)
        )
    except TeamChangeNotAllowed as exc:
        raise PermissionDenied(str(exc)) from exc
    except TeamNotFound as exc:
        raise Http404(str(exc)) from exc
    return _to_team(team_id)


@require_POST
def set_team_leader_view(request: HttpRequest, team_id: int, person_id: int) -> HttpResponse:
    form = TeamLeaderForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose leader or not.")
        return _to_team(team_id)
    try:
        set_team_leader.execute(
            current_workspace_id(request),
            team_id,
            person_id,
            form.cleaned_data["leader"],
            actor=current_actor(request),
        )
    except TeamChangeNotAllowed as exc:
        raise PermissionDenied(str(exc)) from exc
    except TeamNotFound as exc:
        raise Http404(str(exc)) from exc
    except NotInTeam as exc:
        messages.error(request, str(exc))
    return _to_team(team_id)


def _require_invitations() -> None:
    """404 while invitations are off (INVITATIONS_ENABLED, or no email):
    nothing may be invited, resent or revoked behind the hidden form."""
    if not invitations_available.execute():
        raise Http404("Invitations are off.")


# What the Members page says of each outcome of a pasted list (K437): the
# level and the sentence around its addresses.
_INVITE_OUTCOMES = {
    InviteOutcome.INVITED: (messages.SUCCESS, "Invite sent to {}."),
    InviteOutcome.MEMBER: (messages.INFO, "Already in this workspace: {}."),
    InviteOutcome.PENDING: (
        messages.INFO,
        "Already invited, not sent again: {}. Resend sends a new link; to change the role, revoke and invite again.",
    ),
    InviteOutcome.INVALID: (messages.ERROR, "Not an email address: {}."),
    InviteOutcome.LIMITED: (
        messages.ERROR,
        "Not sent, too many invites recently. Try again later: {}.",
    ),
}


@require_POST
def invite_view(request: HttpRequest) -> HttpResponse:
    _require_invitations()
    form = InviteForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Paste email addresses and pick Member or Owner.")
        return redirect("workspaces:members")
    try:
        results = invite_person.execute(
            current_workspace_id(request),
            form.cleaned_data["emails"],
            form.cleaned_data["role"],
            actor=current_actor(request),
        )
    except NotAnOwner as exc:
        raise PermissionDenied(str(exc)) from exc
    except (BlankInviteEmail, TooManyInviteEmails) as exc:
        messages.error(request, str(exc))
        return redirect("workspaces:members")
    # An address with an account reads like one without (no enumeration).
    for outcome, emails in group_invite_results(results):
        level, sentence = _INVITE_OUTCOMES[outcome]
        messages.add_message(request, level, sentence.format(", ".join(emails)))
    return redirect("workspaces:members")


@require_POST
def resend_invitation_view(request: HttpRequest, invitation_id: int) -> HttpResponse:
    _require_invitations()
    try:
        email = resend_invitation.execute(
            current_workspace_id(request), invitation_id, actor=current_actor(request)
        )
    except NotAnOwner as exc:
        raise PermissionDenied(str(exc)) from exc
    except InvitationNotFound as exc:
        raise Http404(str(exc)) from exc
    except TooManyInvitations as exc:
        messages.error(request, str(exc))
        return redirect("workspaces:members")
    messages.success(request, f"New invite sent to {email}. The old link no longer works.")
    return redirect("workspaces:members")


@require_POST
def revoke_invitation_view(request: HttpRequest, invitation_id: int) -> HttpResponse:
    _require_invitations()
    try:
        email = revoke_invitation.execute(
            current_workspace_id(request), invitation_id, actor=current_actor(request)
        )
    except NotAnOwner as exc:
        raise PermissionDenied(str(exc)) from exc
    except InvitationNotFound as exc:
        raise Http404(str(exc)) from exc
    messages.success(request, f"Invite to {email} revoked.")
    return redirect("workspaces:members")


# The token of the link being accepted, moved off the URL on the first
# visit (as Django's password reset does): the page and its forms then live
# at /invite/accept/, so the token never sits in the address bar, a Referer,
# the history or an error report of a later request.
_INVITE_TOKEN = "workspaces.invitation_token"


@login_not_required
@require_GET
def accept_invitation_view(request: HttpRequest, token: str) -> HttpResponse:
    """The emailed link (K141.3): keep the token in the session and go to
    the accept page. Checked there, so every link redirects alike."""
    _require_invitations()
    request.session[_INVITE_TOKEN] = token
    return redirect("workspaces:accept_page")


@login_not_required
@require_http_methods(["GET", "POST"])
def accept_page_view(request: HttpRequest) -> HttpResponse:
    """What the invitation in the session asks of whoever opened it: make
    an account, sign in, switch accounts, join, or why not. POST is the
    screen's one action: join (signed in) or make the account and join
    (nobody signed in). Every unusable link gets the same page."""
    _require_invitations()
    token = request.session.get(_INVITE_TOKEN)
    person = person_from_user(request.user)
    if token is None:
        return _unusable(request)
    try:
        page = open_invitation.execute(token, person)
    except InvitationUnusable:
        return _unusable(request)
    if request.method == "POST" and person is not None:
        return _join(request, token, person)
    form = SignUpForm(request.POST or None, email=page.email)
    if page.screen is AcceptScreen.SIGN_UP and form.is_valid():
        return _sign_up(request, token, form, page.workspace_name)
    if request.method == "POST" and page.screen is not AcceptScreen.SIGN_UP:
        # Signing up for an email with an account: the page says sign in.
        return redirect("workspaces:accept_page")
    return render(
        request,
        "workspaces/accept_invitation.html",
        {"page": page, "form": form, "password_help": password_validators_help_texts()},
    )


def _unusable(request: HttpRequest) -> HttpResponse:
    """Wrong, expired, revoked, used or replaced: one page for all, which
    names neither the workspace nor the email."""
    request.session.pop(_INVITE_TOKEN, None)
    return render(request, "workspaces/accept_invitation.html", {"page": None})


def _sign_up(
    request: HttpRequest, token: str, form: SignUpForm, workspace_name: str
) -> HttpResponse:
    try:
        user = sign_up_and_accept.execute(
            token,
            form.cleaned_data["name"],
            form.cleaned_data["password"],
            device_id=device_id_of(request),
        )
    except InvitationUnusable:
        return _unusable(request)
    except AccountExists:
        # Made since the page was shown: it now says sign in.
        return redirect("workspaces:accept_page")
    # The session keeps its data across login (a new key, same contents).
    login(request, user, backend="core.auth_backends.EmailBackend")
    request.session.pop(_INVITE_TOKEN, None)
    messages.success(request, f"You joined {workspace_name}.")
    return redirect("core:my_boards")


def _join(request: HttpRequest, token: str, person: Person) -> HttpResponse:
    try:
        name = accept_invitation.execute(token, person)
    except InvitationUnusable:
        return _unusable(request)
    except (WrongAccount, WorkspaceNotEmpty, AlreadyMember):
        # The page showed a join, but things changed since (another tab):
        # show it again, from what is true now.
        return redirect("workspaces:accept_page")
    request.session.pop(_INVITE_TOKEN, None)
    messages.success(request, f"You joined {name}.")
    return redirect("core:my_boards")


@login_not_required
@require_POST
def switch_account_view(request: HttpRequest) -> HttpResponse:
    """Sign out and sign in with the invited email, keeping the invitation:
    logging out empties the session, so its token is put back."""
    _require_invitations()
    token = request.session.get(_INVITE_TOKEN)
    logout(request)
    if token is not None:
        request.session[_INVITE_TOKEN] = token
    return redirect(f"{reverse('core:login')}?next={reverse('workspaces:accept_page')}")


# The public sign-up (K166.2, design approval #148). The emailed link's
# token moves to the session on the first visit, as an invitation's does,
# so the page and its form live at /signup/finish/. The address typed on
# the first step is kept for "Check your email" and "send it again".
_SIGNUP_TOKEN = "workspaces.signup_token"
_SIGNUP_EMAIL = "workspaces.signup_email"
_SPAM_CHECK_DOWN = "We could not run the bot check. Try again in a minute."


def _require_signup() -> None:
    """404 while sign-up is closed (SIGNUP_ENABLED, email or Turnstile)."""
    if not signup_available.execute():
        raise Http404("Sign-up is off.")


@login_not_required
@require_http_methods(["GET", "POST"])
@tracks_page_view
def signup_view(request: HttpRequest) -> HttpResponse:
    """The email step: Turnstile, then the link is emailed. Every address
    that passes the bot check gets "Check your email", over a limit or not,
    with an account or not."""
    _require_signup()
    if request.user.is_authenticated:
        return redirect("core:my_boards")
    form = SignupEmailForm(
        request.POST or None, initial={"email": request.session.get(_SIGNUP_EMAIL, "")}
    )
    errors: dict[str, str] = {}
    if form.is_valid():
        try:
            request_signup.execute(_signup_request(request, form))
        except InvalidLoginEmail as exc:
            form.add_error("email", str(exc))
        except SpamCheckFailed as exc:
            errors["captcha"] = str(exc)
        except SpamCheckUnavailable:
            errors["banner"] = _SPAM_CHECK_DOWN
        else:
            # As the link's row stores it, which the use case just accepted.
            request.session[_SIGNUP_EMAIL] = normalize_login_email(form.cleaned_data["email"])
            return redirect("workspaces:signup_sent")
    return render(
        request,
        "workspaces/signup.html",
        {
            "form": form,
            "captcha_field": SignupEmailForm.CAPTCHA_FIELD,
            "captcha_error": errors.get("captcha", ""),
            "banner": errors.get("banner", ""),
            "site_key": spam_check.site_key(),
        },
    )


def _signup_request(request: HttpRequest, form: SignupEmailForm) -> SignupRequest:
    forwarded = request.META.get(settings.CLIENT_IP_HEADER, "") if settings.CLIENT_IP_HEADER else ""
    return SignupRequest(
        email=form.cleaned_data["email"],
        captcha=form.cleaned_data[SignupEmailForm.CAPTCHA_FIELD],
        client_ip=client_ip(forwarded, request.META.get("REMOTE_ADDR", "")),
        hostname=split_domain_port(request.get_host())[0],
        device_id=device_id_of(request),
    )


@login_not_required
@require_GET
def signup_sent_view(request: HttpRequest) -> HttpResponse:
    """The "Check your email" page: the same words for every address."""
    _require_signup()
    if request.user.is_authenticated:
        return redirect("core:my_boards")
    email = request.session.get(_SIGNUP_EMAIL)
    if email is None:
        return redirect("workspaces:signup")
    hours = int(SIGNUP_LINK_LIFETIME.total_seconds() // 3600)
    return render(request, "workspaces/signup_sent.html", {"email": email, "hours": hours})


@login_not_required
@require_GET
def signup_link_view(request: HttpRequest, token: str) -> HttpResponse:
    """The emailed link: keep the token in the session and go to the page.
    Checked there, so every link redirects alike."""
    _require_signup()
    request.session[_SIGNUP_TOKEN] = token
    return redirect("workspaces:signup_finish")


@login_not_required
@require_http_methods(["GET", "POST"])
def signup_finish_view(request: HttpRequest) -> HttpResponse:
    """Name and password for the confirmed address and, with a pending
    invitation to it, join that team or start a workspace. One POST makes
    the account, signs the person in and goes home: the team's board, or
    the onboarding of a new workspace (K149)."""
    _require_signup()
    if request.user.is_authenticated:
        return redirect("core:my_boards")
    token = request.session.get(_SIGNUP_TOKEN)
    if token is None:
        return _signup_page(request, "unusable")
    try:
        page = open_signup.execute(token)
    except SignupLinkUnusable:
        return _signup_page(request, "unusable")
    except AccountExists:
        return _signup_page(request, "account_exists")
    invitation = page.invitation
    form = SignupFinishForm(
        request.POST or None,
        email=page.email,
        invitation_id=invitation.id if invitation else None,
    )
    if form.is_valid():
        return _complete_signup(request, token, form, invitation)
    return render(
        request,
        "workspaces/signup_finish.html",
        {"page": page, "form": form, "password_help": password_validators_help_texts()},
    )


def _signup_page(request: HttpRequest, screen: str) -> HttpResponse:
    """A dead link (wrong, expired, used: one page for all, which names no
    address) or an address that has an account since the link was sent."""
    request.session.pop(_SIGNUP_TOKEN, None)
    return render(request, "workspaces/signup_finish.html", {"screen": screen})


def _complete_signup(
    request: HttpRequest,
    token: str,
    form: SignupFinishForm,
    invitation: SignupInvitation | None,
) -> HttpResponse:
    invitation_id = form.cleaned_data["invitation"]
    try:
        user = complete_signup.execute(
            token,
            form.cleaned_data["name"],
            form.cleaned_data["password"],
            invitation_id,
            device_id=device_id_of(request),
        )
    except SignupLinkUnusable:
        return _signup_page(request, "unusable")
    except AccountExists:
        return _signup_page(request, "account_exists")
    except InvitationUnusable:
        # Revoked between the page's read and the account: nothing was made
        # and the link still works; the page shows again without the invite.
        messages.error(request, INVITATION_GONE)
        return redirect("workspaces:signup_finish")
    login(request, user, backend="core.auth_backends.EmailBackend")
    request.session.pop(_SIGNUP_TOKEN, None)
    request.session.pop(_SIGNUP_EMAIL, None)
    if invitation is not None and invitation_id is not None:
        messages.success(request, f"You joined {invitation.workspace_name}.")
    return redirect("core:my_boards")
