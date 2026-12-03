class OAuthError(Exception):
    """Base class for every oauth domain error."""


class InvalidClientMetadata(OAuthError):
    """A dynamic registration (RFC 7591) asks for something this server does
    not allow. `error` is the RFC 7591 error code the client gets."""

    def __init__(self, error: str, description: str) -> None:
        super().__init__(description)
        self.error = error


class RegistrationQuotaExceeded(OAuthError):
    """Too many dynamic registrations in the last hour (D16)."""

    def __init__(self) -> None:
        super().__init__("Too many client registrations right now. Try again later.")


class UnknownClient(OAuthError):
    """No OAuth client with that client_id."""

    def __init__(self) -> None:
        super().__init__("Unknown OAuth client.")


class NoCodeIssued(OAuthError):
    """An approval the toolkit refused: no authorization code was stored,
    so no connection is written."""

    def __init__(self) -> None:
        super().__init__("No authorization code was issued.")
