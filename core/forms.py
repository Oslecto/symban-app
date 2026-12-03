from typing import Any

from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.base_user import AbstractBaseUser
from django.core.exceptions import ValidationError
from django.http import HttpRequest

# One message for every failure (unknown email, wrong password, inactive
# person) so the page does not reveal which emails have an account.
INVALID_LOGIN = "Incorrect email or password. Please try again."


class EmailLoginForm(forms.Form):
    """LoginView's form, by email. Same interface as AuthenticationForm
    (`request` first, `get_user()`), which LoginView relies on."""

    email = forms.EmailField(max_length=254)
    password = forms.CharField(strip=False)

    # Any: forwarded untouched to forms.Form, whose own signature is untyped.
    def __init__(self, request: HttpRequest | None = None, *args: Any, **kwargs: Any) -> None:
        self.request = request
        self.user_cache: AbstractBaseUser | None = None
        super().__init__(*args, **kwargs)

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean() or {}
        email = cleaned_data.get("email")
        password = cleaned_data.get("password")
        if email and password:
            self.user_cache = authenticate(self.request, email=email, password=password)
            if self.user_cache is None:
                raise ValidationError(INVALID_LOGIN, code="invalid_login")
        return cleaned_data

    def get_user(self) -> AbstractBaseUser | None:
        return self.user_cache
