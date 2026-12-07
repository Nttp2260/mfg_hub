"""REST API of EMD Portal (emd-portal/src/entities/dataset/api/http.js), under /api/emd/ (MFG-Hub-BE app "executive_mfg_dashboard").
Reading needs any role in the "executive_mfg_dashboard" app (EMD Portal); uploading, pinning and deleting need Staff or above.
Every upload belongs to one production area; members only see uploads of their areas."""
import json
import re
from datetime import date

from django.db import transaction
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.accounts.models import ProductionArea, RoleLevel
from apps.core.permissions import HasAppRole, area_ids

from .models import Upload

# This module is the MFG-Hub-BE app of the same name (HUB_APPS): its roles and production areas.
APP = "executive_mfg_dashboard"
CanUse = HasAppRole(APP, read=RoleLevel.USER, write=RoleLevel.STAFF)

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
TABLES = ("tRolling", "tDaily", "tPlan", "tDate", "tModel", "tMRP")


def bad(message):
    raise ValidationError({"detail": message})


def read_json_part(request, name):
    part = request.FILES.get(name)
    raw = part.read() if part else request.data.get(name)
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        bad(f"{name} must be JSON")


def visible(request):
    """Uploads in the areas this member may see."""
    return Upload.objects.filter(area_id__in=area_ids(request.user, APP)).select_related("area")


def allowed_area(request, name):
    area = ProductionArea.objects.filter(app=APP, name=name).first() if name else None
    if area is None or area.id not in area_ids(request.user, APP):
        bad(f"Unknown production area '{name}', or you are not assigned to it." if name else "area is required")
    return area


def check_month(value):
    if not MONTH_RE.match(str(value or "")):
        bad("month must look like 2026-12")
    return value


@api_view(["GET", "POST"])
@permission_classes([CanUse])
def uploads(request):
    if request.method == "GET":
        uploads = visible(request)
        if request.query_params.get("area"):
            uploads = uploads.filter(area__name=request.query_params["area"])
        return Response([u.to_api() for u in uploads])

    file = request.FILES.get("file")
    if not file:
        bad("Missing file")
    if not file.name.lower().endswith((".xlsx", ".xlsm")):
        bad("Only .xlsx files can be uploaded")
    meta = read_json_part(request, "meta")
    tables = read_json_part(request, "tables")
    if not isinstance(meta, dict) or not isinstance(tables, dict):
        bad("meta and tables must be JSON objects")

    as_of = None
    if meta.get("asOf"):
        try:
            as_of = date.fromisoformat(meta["asOf"])
        except ValueError:
            bad("asOf must be a date like 2026-12-14")

    upload = Upload(
        area=allowed_area(request, meta.get("area")),
        file_name=file.name, size=file.size, month=check_month(meta.get("month")), as_of=as_of,
        uploaded_by=request.user.get_username(),
        tables={k: v for k, v in tables.items() if k in TABLES and isinstance(v, list)},
    )
    upload.file.save(file.name, file, save=False)
    upload.save()
    return Response(upload.to_api(), status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
@permission_classes([CanUse])
def upload_detail(request, pk):
    upload = get_object_or_404(visible(request), pk=pk)

    if request.method == "DELETE":
        upload.file.delete(save=False)
        upload.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    patch = request.data
    if "month" in patch and check_month(patch["month"]) != upload.month:
        upload.month = patch["month"]
        upload.pinned = False  # a pin belongs to the old month
    with transaction.atomic():
        if "pinned" in patch:
            upload.pinned = bool(patch["pinned"])
            if upload.pinned:
                Upload.objects.filter(area=upload.area, month=upload.month).exclude(pk=upload.pk).update(pinned=False)
        upload.save()
    return Response(upload.to_api())


@api_view(["GET"])
@permission_classes([CanUse])
def upload_tables(request, pk):
    return Response({"tables": get_object_or_404(visible(request), pk=pk).tables})


@api_view(["GET"])
@permission_classes([CanUse])
def upload_file(request, pk):
    upload = get_object_or_404(visible(request), pk=pk)
    return FileResponse(upload.file.open("rb"), as_attachment=True, filename=upload.file_name)
