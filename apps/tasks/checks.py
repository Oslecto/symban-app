"""System checks of the tasks app, registered in apps.py."""

from typing import Any

from django.core.checks import CheckMessage, Info

from apps.tasks.gateways import attachment_storage_gateway


def attachments_storage(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """`check --deploy`: say when attachments (K85) are off.

    Info, not Warning, on purpose: CI runs `check --deploy --fail-level
    WARNING` with production settings and no bucket, and a deploy without
    one is valid (the app runs, attachments are off until the variables
    exist). A Warning would fail CI, and silencing it in prod.py would also
    hide it from the real deploy log, which is where it is useful.

    Any: Django's check signature (app configs or None, plus keyword
    options it may grow).
    """
    if attachment_storage_gateway.is_configured():
        return []
    return [
        Info(
            "Attachments are off: there is no storage for them.",
            hint=(
                "Set ATTACHMENTS_S3_BUCKET, ATTACHMENTS_S3_ENDPOINT_URL, "
                "ATTACHMENTS_S3_ACCESS_KEY_ID and ATTACHMENTS_S3_SECRET_ACCESS_KEY "
                "on the web and the worker service."
            ),
            id="tasks.I001",
        )
    ]
