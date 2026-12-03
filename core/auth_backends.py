import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.base_user import AbstractBaseUser
from django.http import HttpRequest

logger = logging.getLogger(__name__)


class EmailBackend(ModelBackend):
    """Sign a person in by email instead of username (the /login/ page).

    The signature takes `email=` on purpose: django.contrib.auth.authenticate
    skips a backend whose signature does not bind the credentials, so the
    admin's username login reaches ModelBackend and never this one, and the
    login page's email never reaches ModelBackend as a username. Both
    arguments are required for the same reason: a call without them skips
    this backend instead of reaching it.
    """

    def authenticate(  # type: ignore[override]  # email= instead of username= is the point (see docstring)
        self,
        request: HttpRequest | None,
        email: str,
        password: str,
    ) -> AbstractBaseUser | None:
        matches = list(get_user_model()._default_manager.filter(email__iexact=email)[:2])
        if len(matches) != 1:
            if matches:
                # Django does not make User.email unique. With two matches we
                # cannot tell who is signing in, so nobody is; an admin must
                # fix the duplicate.
                logger.warning("Sign-in refused: more than one user has this email.")
            # Hash anyway so the response time does not reveal whether the
            # email has an account (same mitigation as ModelBackend).
            get_user_model()().set_password(password)
            return None
        user = matches[0]
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
