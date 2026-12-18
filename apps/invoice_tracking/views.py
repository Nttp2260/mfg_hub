from io import BytesIO

from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from openpyxl import Workbook
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.accounts.models import ProductionArea, RoleLevel
from apps.core.permissions import HasAppRole, area_ids, role_level

from .api import COLUMNS, KEY_TO_FIELD, PICKABLE_STATUSES, editable_fields, to_api
from .imports import StaleBatch, apply_batch, create_batch
from .models import ChangeLog, ImportBatch, Mrp, Shipment, Source, Status
from .parser import ParseError, parse_workbook

APP = "invoice_tracking"
CanImport = HasAppRole(APP, read=RoleLevel.STAFF)
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


def get_area(request):
    """The production area of this request: ?area=<name> (or "area" in the body), one the member is assigned to.
    May be left out when the member has exactly one area."""
    name = str(request.query_params.get("area") or request.data.get("area") or "").strip()
    allowed = ProductionArea.objects.filter(app=APP, id__in=area_ids(request.user, APP))
    if not name:
        if len(allowed) == 1:
            return allowed[0]
        raise ValidationError({"detail": "Pick a production area (area=<name>)."})
    area = next((a for a in allowed if a.name == name), None)
    if area is None:
        raise PermissionDenied(f"You have no access to production area {name}.")
    return area


def check_area(request, obj):
    """404 for rows and uploads of areas the member may not see."""
    if obj.area_id not in area_ids(request.user, APP):
        raise Http404
    return obj


def batch_summary(batch):
    return {
        "id": batch.pk,
        "area": batch.area.name,
        "fileName": batch.file_name,
        "snapshotAt": batch.snapshot_at.isoformat() if batch.snapshot_at else None,
        "state": batch.state,
        "uploadedBy": batch.uploaded_by.get_username(),
        "createdAt": batch.created_at.isoformat(),
        "appliedAt": batch.applied_at.isoformat() if batch.applied_at else None,
        "counts": batch.diff.get("counts", {}),
    }


@api_view(["GET", "POST"])
@permission_classes([CanImport])
def imports(request):
    """GET: recent uploads. POST (multipart, field "file"): parse and diff, nothing is written to Shipment yet."""
    area = get_area(request)
    if request.method == "GET":
        return Response([batch_summary(b) for b in ImportBatch.objects.filter(area=area).select_related("uploaded_by", "area")[:50]])

    upload = request.FILES.get("file")
    if upload is None:
        raise ValidationError({"detail": "Choose an Excel file to upload (field: file)."})
    if upload.size > MAX_UPLOAD_BYTES:
        raise ValidationError({"detail": "The file is larger than 20 MB."})
    try:
        parsed = parse_workbook(upload)
    except ParseError as error:
        raise ValidationError({"detail": str(error)})
    batch = create_batch(parsed, upload.name, request.user, area)
    return Response({**batch_summary(batch), "preview": batch.diff}, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([CanImport])
def import_detail(request, pk):
    batch = check_area(request, get_object_or_404(ImportBatch.objects.select_related("uploaded_by", "area"), pk=pk))
    return Response({**batch_summary(batch), "preview": batch.diff})


@api_view(["POST"])
@permission_classes([CanImport])
def import_confirm(request, pk):
    """Body: {"useFile": "all"} or {"useFile": [{"deliveryOrder": "...", "field": "status"}, ...]}: conflicts where
    the file's Status / Pallet/QTY / Note replaces the app's value. Default: keep the app's values."""
    check_area(request, get_object_or_404(ImportBatch, pk=pk))
    choice = request.data.get("useFile") or []
    if choice == "all":
        use_file = "all"
    elif isinstance(choice, list):
        try:
            use_file = {(str(c["deliveryOrder"]), str(c["field"])) for c in choice}
        except (KeyError, TypeError):
            raise ValidationError({"detail": 'useFile items need "deliveryOrder" and "field".'})
    else:
        raise ValidationError({"detail": 'useFile must be "all" or a list.'})
    try:
        batch = apply_batch(pk, request.user, use_file)
    except StaleBatch as error:
        return Response({"detail": str(error)}, status=status.HTTP_409_CONFLICT)
    return Response(batch_summary(batch))


# ---- Shipments -------------------------------------------------------------------------------------------------
CanRead = HasAppRole(APP, read=RoleLevel.USER)
CanEditManual = HasAppRole(APP, read=RoleLevel.USER, write=RoleLevel.STAFF)
TEXT_LIMITS = {"mrp": 20, "model": 100, "pallet_qty": 255}


def clean_changes(request, shipment, body):
    """Frontend keys -> {field: value}, refusing fields this role may not change."""
    allowed = editable_fields(role_level(request.user, APP), shipment)
    changes = {}
    for key, value in body.items():
        field = KEY_TO_FIELD.get(key)
        if field is None:
            raise ValidationError({"detail": f"Unknown field '{key}'."})
        if field not in allowed:
            raise PermissionDenied(f"Your role cannot change {key} on this row.")
        value = "" if value is None else str(value).strip() if field != "note" else str(value)
        if field == "status" and value not in PICKABLE_STATUSES:
            raise ValidationError({"detail": f"Status must be one of {', '.join(PICKABLE_STATUSES)}."})
        if field in TEXT_LIMITS and len(value) > TEXT_LIMITS[field]:
            raise ValidationError({"detail": f"{key} is longer than {TEXT_LIMITS[field]} characters."})
        changes[field] = value
    return changes


def save_changes(shipment, changes, user):
    for field, value in changes.items():
        old = getattr(shipment, field)
        if old == value:
            continue
        ChangeLog.objects.create(shipment=shipment, field=field, old_value=old or "", new_value=value, user=user)
        setattr(shipment, field, value)
    shipment.updated_by = user
    shipment.save()


@api_view(["GET", "POST"])
@permission_classes([CanEditManual])
def shipments(request):
    """GET: every row (?active=0 adds rows no longer in the file). With ?updated_since=<the last "now"> only rows
    changed since, deleted manual rows included as {"id", "deleted": true}. Poll with the returned "now".
    POST (Staff+): add a manual "No Invoice" row {area, mrp, model, pallet, note}.
    Every call works on one production area (?area=<name>)."""
    area = get_area(request)
    if request.method == "POST":
        probe = Shipment(source=Source.MANUAL)
        changes = clean_changes(request, probe, {k: v for k, v in request.data.items() if k != "area"})
        if not changes.get("model"):
            raise ValidationError({"detail": "model is required."})
        with transaction.atomic():
            row = Shipment.objects.create(area=area, source=Source.MANUAL, invoice="No Invoice", status=Status.NO_INVOICE,
                                          updated_by=request.user, **changes)
            ChangeLog.objects.create(shipment=row, field="created", new_value=row.model, user=request.user)
        return Response(to_api(row), status=status.HTTP_201_CREATED)

    now = timezone.now()  # taken before the query, so nothing changed meanwhile is missed by the next poll
    rows = Shipment.objects.filter(area=area).select_related("updated_by")
    since = request.query_params.get("updated_since")
    if since:
        since_at = parse_datetime(since)
        if since_at is None:
            raise ValidationError({"detail": "updated_since must be an ISO date-time (use the last response's now)."})
        rows = rows.filter(updated_at__gte=since_at)
    else:
        rows = rows.filter(deleted_at__isnull=True)
        if request.query_params.get("active", "1") != "0":
            rows = rows.filter(is_active=True)
    return Response({"now": now.isoformat(), "full": not since, "rows": [to_api(s) for s in rows]})


@api_view(["PATCH", "DELETE"])
@permission_classes([CanRead])
def shipment_detail(request, pk):
    """PATCH {status | pallet | note, and mrp | model on manual rows}: fields checked against the role.
    DELETE (Staff+): manual rows only."""
    with transaction.atomic():
        shipment = check_area(request, get_object_or_404(Shipment.objects.select_for_update(), pk=pk, deleted_at__isnull=True))
        if request.method == "DELETE":
            if shipment.source != Source.MANUAL or role_level(request.user, APP) < RoleLevel.STAFF:
                raise PermissionDenied("Only MFG (Staff or above) can delete, and only No Invoice rows.")
            shipment.deleted_at = timezone.now()
            save_changes(shipment, {}, request.user)
            ChangeLog.objects.create(shipment=shipment, field="deleted", old_value=shipment.model, user=request.user)
            return Response(status=status.HTTP_204_NO_CONTENT)
        if not request.data:
            raise ValidationError({"detail": "Nothing to change."})
        save_changes(shipment, clean_changes(request, shipment, request.data), request.user)
    return Response(to_api(shipment))


@api_view(["GET"])
@permission_classes([CanRead])
def shipment_history(request, pk):
    shipment = check_area(request, get_object_or_404(Shipment, pk=pk))
    return Response([
        {"field": c.field, "old": c.old_value, "new": c.new_value, "at": c.at.isoformat(),
         "user": c.user.get_username() if c.user else None, "fromUpload": c.batch_id is not None}
        for c in shipment.changes.select_related("user")[:200]
    ])


@api_view(["GET"])
@permission_classes([CanRead])
def mrps(request):
    """Dropdown lists, and when the last upload was applied (rows changed after it were edited in the app)."""
    area = get_area(request)
    last = ImportBatch.objects.filter(area=area, state=ImportBatch.State.APPLIED).order_by("-applied_at").first()
    return Response({"area": area.name, "mrps": list(Mrp.objects.filter(area=area).values_list("code", flat=True)), "statuses": PICKABLE_STATUSES,
                     "lastImportAt": last.applied_at.isoformat() if last else None})


@api_view(["GET"])
@permission_classes([CanRead])
def export(request):
    """The current data as .xlsx, laid out like the uploaded file: invoice rows, No Invoice rows, then a tMRP sheet."""
    area = get_area(request)
    wb = Workbook()
    ws = wb.active
    ws.title = area.name[:31]
    ws.append([header for _, _, header in COLUMNS])
    live = Shipment.objects.filter(area=area, is_active=True, deleted_at__isnull=True)
    for s in list(live.filter(source=Source.SAP)) + list(live.filter(source=Source.MANUAL)):
        ws.append([getattr(s, field) for _, field, _ in COLUMNS])
    for i, (_, field, header) in enumerate(COLUMNS, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = max(12, min(40, len(header) + 4))
        if field in ("plan_gi", "actual_gi"):
            for cell in ws.iter_cols(min_col=i, max_col=i, min_row=2):
                for c in cell:
                    c.number_format = "m/d/yyyy"
    mrp_sheet = wb.create_sheet("tMRP")
    mrp_sheet.append(["MRP CONTROLLLER"])
    for code in Mrp.objects.filter(area=area).values_list("code", flat=True):
        mrp_sheet.append([code])
    out = BytesIO()
    wb.save(out)
    name = f"{area.name} Shipment Status {timezone.localdate():%Y-%m-%d}.xlsx"
    response = HttpResponse(out.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response
