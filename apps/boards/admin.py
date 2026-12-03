from django.contrib import admin
from django.http import HttpRequest

from apps.boards.models import Board


@admin.register(Board)
class BoardAdmin(admin.ModelAdmin):
    list_display = ("name", "workspace", "created_at")
    list_select_related = ("workspace",)
    list_filter = ("workspace",)
    search_fields = ("name",)
    readonly_fields = ("created_at",)

    # Read-only: the default ModelForm saves straight to the ORM and skips
    # normalize_board_name and the duplicate check in create_board, so
    # "  Agent   queue " and "Agent queue" would become two rows. Re-enable
    # once an admin form goes through the use case.
    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Board | None = None) -> bool:
        return False

    # Same reason for delete: every board write goes through a use case, and
    # there is no delete use case yet.
    def has_delete_permission(self, request: HttpRequest, obj: Board | None = None) -> bool:
        return False
