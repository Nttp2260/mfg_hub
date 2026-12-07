"""Building blocks every MFG-Hub-BE app uses for access control.

    from apps.core.permissions import HasAppRole
    from apps.accounts.models import RoleLevel

    @permission_classes([HasAppRole("executive_mfg_dashboard", read=RoleLevel.USER, write=RoleLevel.STAFF)])

A member's access to an app comes from their AppRole row for that app (none = no access).
Django superusers count as Administrator in every app, with all areas.
"""
from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.accounts.models import AppRole, ProductionArea, RoleLevel


def get_app_role(user, app):
    """The member's AppRole for `app`, or None."""
    if not user or not user.is_authenticated:
        return None
    return AppRole.objects.filter(member=user, app=app).prefetch_related("areas").first()


def role_level(user, app):
    """RoleLevel number for `app`; 0 when the member has no access."""
    if not user or not user.is_authenticated:
        return 0
    if user.is_superuser:
        return RoleLevel.ADMINISTRATOR
    role = get_app_role(user, app)
    return role.role_level if role else 0


def area_ids(user, app):
    """Ids of the production areas the member may see in `app`."""
    app_areas = ProductionArea.objects.filter(app=app)
    if role_level(user, app) >= RoleLevel.ADMINISTRATOR:
        return set(app_areas.values_list("id", flat=True))
    role = get_app_role(user, app)
    if role is None:
        return set()
    if role.all_areas:
        return set(app_areas.values_list("id", flat=True))
    return {a.id for a in role.areas.all() if a.app == app}


def app_roles(member):
    """Summary sent to frontends: { app: { role, roleName, allAreas, areas } }."""
    names = {}
    for app, name in ProductionArea.objects.values_list("app", "name"):
        names.setdefault(app, []).append(name)
    out = {}
    for r in member.app_roles.prefetch_related("areas"):
        all_areas = r.all_areas or r.role_level >= RoleLevel.ADMINISTRATOR
        out[r.app] = {
            "role": r.role_level,
            "roleName": r.get_role_level_display(),
            "allAreas": all_areas,
            "areas": names.get(r.app, []) if all_areas else sorted(a.name for a in r.areas.all() if a.app == r.app),
        }
    if member.is_superuser:
        from django.conf import settings
        for app in settings.HUB_APPS:
            out[app] = {"role": int(RoleLevel.ADMINISTRATOR), "roleName": RoleLevel.ADMINISTRATOR.label,
                        "allAreas": True, "areas": names.get(app, [])}
    return out


def HasAppRole(app, read=RoleLevel.USER, write=None):
    """Permission class: reading needs `read`, changing (POST/PATCH/DELETE...) needs `write` (default: `read`)."""
    write = write or read

    class _HasAppRole(BasePermission):
        def has_permission(self, request, view):
            level = role_level(request.user, app)
            if level < read:
                self.message = f"You do not have access to {app}. Ask an administrator."
                return False
            if request.method not in SAFE_METHODS and level < write:
                self.message = f"Your role in {app} cannot change data. {RoleLevel(write).label} or above is required."
                return False
            return True

    _HasAppRole.__name__ = f"HasAppRole_{app}"
    return _HasAppRole
