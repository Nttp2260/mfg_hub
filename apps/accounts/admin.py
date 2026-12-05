from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import AppRole, Member, ProductionArea


class AppRoleInline(admin.TabularInline):
    """Pick only areas of the row's own app (other apps' areas are ignored by every access check)."""
    model = AppRole
    extra = 0
    filter_horizontal = ("areas",)


@admin.register(Member)
class MemberAdmin(UserAdmin):
    list_display = ("username", "emp_id", "name", "department", "apps", "is_local", "is_active", "last_login")
    search_fields = ("emp_id", "username", "name", "email", "department")
    list_filter = ("app_roles__app", "is_local", "is_staff", "is_superuser", "is_active")
    ordering = ("-date_joined",)
    readonly_fields = ("last_login", "date_joined")
    inlines = [AppRoleInline]
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Personal info", {"fields": ("emp_id", "name", "email", "department")}),
        ("Access", {"fields": ("is_active", "is_local", "is_staff", "is_superuser")}),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("username", "emp_id", "name", "password1", "password2", "is_local")}),
    )

    @admin.display(description="Apps")
    def apps(self, obj):
        return ", ".join(f"{r.app} ({r.get_role_level_display()})" for r in obj.app_roles.all()) or "—"

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("app_roles")


@admin.register(ProductionArea)
class ProductionAreaAdmin(admin.ModelAdmin):
    list_display = ("name", "app", "description")
    list_filter = ("app",)
    search_fields = ("name",)
