import re

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, ProtectedError
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .members import Actor, member_json
from .models import Member, ProductionArea

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,49}$")
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,99}$")


def admin_actor(request, app):
    actor = Actor(request, app)
    if not actor.is_admin:
        raise PermissionDenied("Only an Administrator of this app can change its settings.")
    return actor


def fail(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({"detail": message, "message": message}, status=code)


def area_json(area):
    return {"id": area.id, "name": area.name, "description": area.description,
            "members": getattr(area, "member_count", None)}


def clean_area(data, area):
    if "name" in data:
        name = str(data["name"]).strip()
        if not NAME_RE.match(name):
            raise ValidationError({"detail": "Area names use letters, digits, space, dot, dash or underscore (up to 50)."})
        area.name = name
    if "description" in data:
        area.description = str(data["description"] or "").strip()[:200]


def save_area(area):
    try:
        with transaction.atomic():
            area.save()
    except IntegrityError:
        raise ValidationError({"detail": f"There is already an area called {area.name}."})


@api_view(["GET", "POST"])
def areas(request, app):
    admin_actor(request, app)
    if request.method == "GET":
        qs = ProductionArea.objects.filter(app=app).annotate(member_count=Count("app_roles", distinct=True))
        return Response([area_json(a) for a in qs])
    area = ProductionArea(app=app)
    if not str(request.data.get("name", "")).strip():
        return fail("Enter a name.")
    clean_area(request.data, area)
    save_area(area)
    area.member_count = 0
    return Response(area_json(area), status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
def area_detail(request, app, pk):
    admin_actor(request, app)
    area = get_object_or_404(ProductionArea, app=app, pk=pk)
    if request.method == "DELETE":
        try:
            area.delete()
        except ProtectedError as exc:
            n = len(exc.protected_objects)
            return fail(f"{area.name} still has {n} uploaded file{'' if n == 1 else 's'}. Delete them first.",
                        status.HTTP_409_CONFLICT)
        return Response(status=status.HTTP_204_NO_CONTENT)
    clean_area(request.data, area)
    save_area(area)
    area.member_count = area.app_roles.count()
    return Response(area_json(area))


def check_password(password, member):
    try:
        validate_password(password, member)
    except DjangoValidationError as exc:
        raise ValidationError({"detail": " ".join(exc.messages)})


@api_view(["POST"])
def local_members(request, app):
    actor = admin_actor(request, app)
    d = request.data
    username = str(d.get("username", "")).strip().lower()
    emp_id = str(d.get("empId", "")).strip()
    name = str(d.get("name", "")).strip()
    password = str(d.get("password", ""))
    if not USERNAME_RE.match(username):
        return fail("Username: 2 or more lowercase letters, digits, dot, dash or underscore.")
    if not emp_id or not name:
        return fail("Enter the employee ID and the name.")
    if Member.objects.filter(username=username).exists():
        return fail(f"{username} already exists. Find them with “Add a person” instead.")
    if Member.objects.filter(emp_id=emp_id).exists():
        return fail(f"Employee ID {emp_id} is already used.")
    member = Member(username=username, emp_id=emp_id, name=name,
                    department=str(d.get("department", "")).strip(), is_local=True)
    check_password(password, member)
    member.set_password(password)
    member.save()
    return Response(member_json(actor, member, None), status=status.HTTP_201_CREATED)


@api_view(["POST"])
def set_password(request, app, pk):
    admin_actor(request, app)
    member = get_object_or_404(Member, pk=pk, is_active=True)
    if not member.is_local or member.is_superuser:
        return fail("Only local accounts have a password here. AD accounts change it in Windows.")
    if member.pk == request.user.pk:
        return fail("Change your own password in Django admin.")
    password = str(request.data.get("password", ""))
    check_password(password, member)
    member.set_password(password)
    member.save(update_fields=["password"])
    return Response(status=status.HTTP_204_NO_CONTENT)
