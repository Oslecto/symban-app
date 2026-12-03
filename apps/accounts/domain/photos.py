from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class AccountPhoto:
    """The signed-in person's photo (K219.3): whether this deployment can
    store one (`enabled`) and the current one, if any."""

    enabled: bool
    image_id: UUID | None
