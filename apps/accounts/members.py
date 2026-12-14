"""Managing who may use an app, from inside the app (instead of Django admin).

    GET    /api/accounts/apps/<app>/members           -> { members, areas, roles, canSetAllAreas }
    GET    /api/accounts/apps/<app>/people?q=…         -> people who signed in at least once, to add
    PUT    /api/accounts/apps/<app>/members/<id>       { role, areas: [names], allAreas } -> member
    DELETE /api/accounts/apps/<app>/members/<id>       -> 204 (removes access; a Manager only removes their own areas;
                                                         removed people are not added back on sign-in)

Rules (the actor's role in that app):
  - Manager or above is needed to see or change anything here.
  - Administrators (and superusers) may do anything, except change or remove themselves.
  - Managers work inside their own areas: they see members who share one of those areas, grant at most
    Supervisor, only add or remove their own areas, never touch other Managers or Administrators,
    and cannot give "all areas".
"""
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.core.permissions import area_ids, role_level

from .models import AppAccessBlock, AppRole, Member, ProductionArea, RoleLevel

def app_members_config(app):
    """settings.HUB_APP_MEMBERS[app]: who manages the app's members, and whether the app has production areas."""
    config = getattr(settings, "HUB_APP_MEMBERS", {}).get(app, {})
    return RoleLevel(config.get("manage_level", RoleLevel.MANAGER)), config.get("areas", True)


def auto_join(member, app):
    """Sign-in from an app with HUB_APP_MEMBERS[app]["auto_join_role"]: give a member with no role that role
    (no production areas, so they see nothing until a manager adds an area). Removed members are not added back."""
    if app not in settings.HUB_APPS or member.is_superuser:
        return
    level = getattr(settings, "HUB_APP_MEMBERS", {}).get(app, {}).get("auto_join_role")
    if not level or AppAccessBlock.objects.filter(member=member, app=app).exists():
        return
    AppRole.objects.get_or_create(member=member, app=app, defaults={"role_level": level})


class Actor:
    def __init__(self, request, app):
        if app not in settings.HUB_APPS:
            raise Http404
        self.user = request.user
        self.level = role_level(self.user, app)
        self.manage_level, self.uses_areas = app_members_config(app)
        if self.level < self.manage_level:
            raise PermissionDenied(f"Only a {self.manage_level.label} or above of this app can manage members.")
        self.is_admin = self.level >= RoleLevel.ADMINISTRATOR
        self.area_ids = area_ids(self.user, app)
        # Non-administrators grant roles below their own (a Manager up to Supervisor, a Supervisor up to Staff).
        self.max_grant = RoleLevel.ADMINISTRATOR if self.is_admin else max(v for v in RoleLevel.values if v < self.level)

    def can_edit(self, member, role):
        if member.pk == self.user.pk:
            return False
        if self.is_admin:
            return not member.is_superuser
        return role is None or role.role_level < self.level


def member_json(actor, member, role):
    all_areas = bool(role and (role.all_areas or role.role_level >= RoleLevel.ADMINISTRATOR))
    return {
        "id": member.pk, "username": member.username, "name": member.name, "empId": member.emp_id,
        "department": member.department, "lastLogin": member.last_login.isoformat() if member.last_login else None,
        "role": role.role_level if role else 0,
        "allAreas": all_areas,
        "areas": sorted(a.name for a in role.areas.all() if a.app == role.app) if role else [],
        "editable": actor.can_edit(member, role),
        "isSelf": member.pk == actor.user.pk,
        "isLocal": member.is_local and not member.is_superuser,
    }


@api_view(["GET"])
def members(request, app):
    actor = Actor(request, app)
    roles = AppRole.objects.filter(app=app).select_related("member").prefetch_related("areas")
    if not actor.is_admin and actor.uses_areas:
        # Also people with no area yet (e.g. added on sign-in), so a manager can give them one.
        roles = roles.filter(Q(areas__in=actor.area_ids) | Q(member=actor.user)
                             | Q(areas__isnull=True, all_areas=False)).distinct()
    areas = ProductionArea.objects.filter(id__in=actor.area_ids)
    return Response({
        "members": sorted((member_json(actor, r.member, r) for r in roles), key=lambda m: (m["name"] or m["username"]).lower()),
        "areas": [a.name for a in areas],
        "roles": [{"value": v, "label": l} for v, l in RoleLevel.choices if v <= actor.max_grant],
        "canSetAllAreas": actor.is_admin,
        "usesAreas": actor.uses_areas,
    })


@api_view(["GET"])
def people(request, app):
    actor = Actor(request, app)
    q = request.query_params.get("q", "").strip()
    if len(q) < 2:
        return Response([])
    found = (Member.objects.filter(is_active=True, is_superuser=False)
             .filter(Q(username__icontains=q) | Q(name__icontains=q) | Q(emp_id__icontains=q))
             .order_by("name")[:20])
    roles = {r.member_id: r for r in AppRole.objects.filter(app=app, member__in=found).prefetch_related("areas")}
    return Response([member_json(actor, m, roles.get(m.pk)) for m in found])


def get_target(actor, app, pk):
    member = Member.objects.filter(pk=pk, is_active=True).first()
    if member is None:
        raise Http404
    role = AppRole.objects.filter(app=app, member=member).prefetch_related("areas").first()
    if not actor.can_edit(member, role):
        raise PermissionDenied("You cannot change this member." if member.pk != actor.user.pk
                               else "You cannot change your own access.")
    return member, role


@api_view(["PUT", "DELETE"])
def member_detail(request, app, pk):
    actor = Actor(request, app)
    member, role = get_target(actor, app, pk)
    current = {a.id for a in role.areas.all() if a.app == app} if role else set()

    if request.method == "DELETE":
        if role is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        keep = set() if actor.is_admin or not actor.uses_areas else current - actor.area_ids
        if keep or (role.all_areas and not actor.is_admin):
            role.areas.set(keep)  # still has areas this Manager does not look after
        else:
            role.delete()
            AppAccessBlock.objects.get_or_create(member=member, app=app, defaults={"blocked_by": actor.user})
        return Response(status=status.HTTP_204_NO_CONTENT)

    data = request.data
    try:
        level = int(data.get("role", 0))
    except (TypeError, ValueError):
        level = 0
    if level not in RoleLevel.values:
        raise ValidationError({"detail": "Pick a role."})
    if level > actor.max_grant:
        raise PermissionDenied(f"You can grant roles up to {RoleLevel(actor.max_grant).label}.")
    if not actor.uses_areas:
        with transaction.atomic():
            AppAccessBlock.objects.filter(member=member, app=app).delete()
            role = role or AppRole(member=member, app=app)
            role.role_level = level
            role.save()
        role = AppRole.objects.prefetch_related("areas").get(pk=role.pk)
        return Response(member_json(actor, member, role))
    all_areas = bool(data.get("allAreas"))
    if all_areas and not actor.is_admin:
        raise PermissionDenied("Only an Administrator can give access to all areas.")

    names = data.get("areas") or []
    wanted = set(ProductionArea.objects.filter(app=app, name__in=names).values_list("id", flat=True))
    if len(wanted) != len(set(names)):
        raise ValidationError({"detail": "Unknown production area."})
    if not actor.is_admin:
        if (wanted ^ current) - actor.area_ids:
            raise PermissionDenied("You can only add or remove your own production areas.")
    if not wanted and not all_areas and level < RoleLevel.ADMINISTRATOR:
        raise ValidationError({"detail": "Pick at least one production area."})

    with transaction.atomic():
        AppAccessBlock.objects.filter(member=member, app=app).delete()
        role = role or AppRole(member=member, app=app)
        role.role_level = level
        role.all_areas = all_areas if actor.is_admin else role.all_areas
        role.save()
        role.areas.set(wanted)
    role = AppRole.objects.prefetch_related("areas").get(pk=role.pk)
    return Response(member_json(actor, member, role))
