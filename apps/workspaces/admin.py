from django.contrib import admin

from apps.workspaces.models import Membership, Workspace


# Writable on purpose, unlike BoardAdmin: the admin is the only way to invite
# a person until invites exist (K141.2). Staff editing a role here bypass
# the Members page's rules (owners only, last owner kept, K141.1) and
# publish nothing: it is a support tool, not a capability.
class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    autocomplete_fields = ("user",)
    readonly_fields = ("joined_at", "revision")


@admin.register(Workspace)
class WorkspaceAdmin(admin.ModelAdmin):
    list_display = ("name", "created_at")
    search_fields = ("name",)
    readonly_fields = ("created_at",)
    inlines = (MembershipInline,)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "workspace", "role", "joined_at")
    list_filter = ("role",)
    list_select_related = ("user", "workspace")
    search_fields = ("user__username", "workspace__name")
    autocomplete_fields = ("user", "workspace")
    readonly_fields = ("joined_at", "revision")
