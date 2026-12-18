from django import forms
from django.conf import settings
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import AppAccessBlock, AppRole, Member, ProductionArea


class SearchableSelect(forms.Select):
    """A plain <select> turned into a type-to-search dropdown with the select2 the admin already ships."""

    def __init__(self, attrs=None, choices=()):
        super().__init__({"class": "searchable-select", "style": "min-width: 16em", **(attrs or {})}, choices)

    class Media:
        js = ("admin/js/vendor/jquery/jquery.min.js", "admin/js/vendor/select2/select2.full.min.js",
              "admin/js/jquery.init.js", "accounts/searchable_select.js")
        css = {"screen": ("admin/css/vendor/select2/select2.min.css", "accounts/searchable_select.css")}


class AppRoleForm(forms.ModelForm):
    app = forms.ChoiceField(choices=[], widget=SearchableSelect)

    class Meta:
        model = AppRole
        fields = "__all__"
        widgets = {"role_level": SearchableSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["app"].choices = [("", "---------")] + [(a, a) for a in settings.HUB_APPS]


class AppRoleInline(admin.TabularInline):
    """Pick only areas of the row's own app (other apps' areas are ignored by every access check)."""
    model = AppRole
    form = AppRoleForm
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


@admin.register(AppAccessBlock)
class AppAccessBlockAdmin(admin.ModelAdmin):
    """People removed from an app that adds everyone on sign-in. Delete a row to let them in again."""
    list_display = ("member", "app", "blocked_by", "at")
    list_filter = ("app",)
