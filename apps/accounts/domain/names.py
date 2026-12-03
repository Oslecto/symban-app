from apps.accounts.domain.exceptions import InvalidPersonName

# Mirrors User.first_name, where the whole name is kept (see create_account).
# The menu renders display_name, which collapses whitespace, so the stored
# name does too: what the person saves is what the avatar and the menu show.
PERSON_NAME_MAX_LENGTH = 150


def normalize_person_name(name: str) -> str:
    normalized = " ".join(name.split())
    if not normalized:
        raise InvalidPersonName("Enter your name.")
    if len(normalized) > PERSON_NAME_MAX_LENGTH:
        raise InvalidPersonName(f"Enter a name of at most {PERSON_NAME_MAX_LENGTH} characters.")
    return normalized
