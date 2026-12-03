"""Error reports keep marked secrets out of the page even when DEBUG is on.

Django's own filter does that only with DEBUG off. Tests and local runs
boot with DEBUG on, and a current password or a confirmation token must
not show up there either.
"""

from django.views.debug import SafeExceptionReporterFilter


class SensitiveReporterFilter(SafeExceptionReporterFilter):
    def is_active(self, request: object) -> bool:
        return True
