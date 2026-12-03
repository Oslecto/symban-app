from dataclasses import dataclass


@dataclass(frozen=True)
class Receiver:
    """Where one delivery goes and the credentials it carries: an agent's
    own webhook, or the workspace webhook (K31.5). "" = not set."""

    url: str
    secret: str
    authorization: str

    @property
    def secrets(self) -> tuple[str, str]:
        """What must never show in an error or a health message."""
        return (self.secret, self.authorization)
