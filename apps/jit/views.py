"""JIT API under /api/jit/. Add ?area=<name>; it may be left out by members with exactly one area.

Who may do what: User reads, Staff records receiving and issues, Supervisor plans and adjusts stock,
Manager edits, deletes and changes settings.
"""
import uuid
from datetime import timedelta
from pathlib import Path

from django.db import transaction
from django.db.models import Count, ProtectedError
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from PIL import Image
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.accounts.models import ProductionArea, RoleLevel
from apps.core.permissions import HasAppRole, area_ids

from .calculations.production_day import (
    check_time, entry_day_and_time, get_schedule, get_settings, now_local, production_day,
)
from .calculations.schedule import Schedule, pieces_for
from .calculations.stock import check_not_negative, lock_parts, stock_by_part
from .models import Issue, Part, PlanLine, ProductModel, Receipt, ShiftPeriod, StockAdjustment
from .reports.dashboard import dashboard_data
from .reports.excel import build_workbook
from .reports.history import history_rows, log_change
from .serializers import (
    AdjustmentFormSerializer, IssueFormSerializer, IssuePreviewSerializer, IssueSerializer, PartSerializer,
    PlanFormSerializer, PlanLineSerializer, ProductModelSerializer, ReceiptFormSerializer, ReceiptSerializer,
    SettingsFormSerializer, ShiftPeriodSerializer, StockAdjustmentSerializer, image_version, validated,
)

APP = "jit"
CanRead = HasAppRole(APP)
CanRecord = HasAppRole(APP, write=RoleLevel.STAFF)
CanPlan = HasAppRole(APP, write=RoleLevel.SUPERVISOR)
CanManage = HasAppRole(APP, write=RoleLevel.MANAGER)

DEFAULT_DAYS = 30
MAX_IMAGE_BYTES = 5 * 1024 * 1024
IMAGE_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
CONTENT_TYPES = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


# ---- Shared by the views below ---------------------------------------------

def fail(message):
    raise ValidationError({"detail": message})


def get_area(request):
    """The area of this request, one the member is assigned to. Other areas answer 404."""
    name = request.query_params.get("area", "").strip()
    allowed = ProductionArea.objects.filter(app=APP, id__in=area_ids(request.user, APP))
    if name:
        return get_object_or_404(allowed, name=name)
    if len(allowed) != 1:
        fail("Pick a production area (area=<name>).")
    return allowed[0]


def get_areas(request):
    """The areas a single row may be in: the one in ?area=, or all areas of the member."""
    if request.query_params.get("area"):
        return [get_area(request)]
    return area_ids(request.user, APP)


def get_record(request, model, pk):
    """A plan line, receipt or issue in one of the member's areas."""
    records = model.objects.select_related("part__product_model__area")
    return get_object_or_404(records, pk=pk, part__product_model__area__in=get_areas(request))


def get_part(request, pk):
    parts = Part.objects.select_related("product_model__area")
    return get_object_or_404(parts, pk=pk, product_model__area__in=get_areas(request))


def model_in_area(area, pk):
    """The model chosen on the screen. pk may be text from the URL."""
    model = ProductModel.objects.filter(area=area, pk=pk).first() if str(pk).isdigit() else None
    if model is None:
        fail("Choose a model.")
    return model


def parts_of_items(model, part_ids):
    """{id: part} for the parts of one request. Each must belong to the model and appear once."""
    if len(set(part_ids)) != len(part_ids):
        fail("The same part is in the list twice.")
    parts_by_id = {part.pk: part for part in model.parts.filter(pk__in=part_ids)}
    if len(parts_by_id) != len(part_ids):
        fail("A part does not belong to this model.")
    return parts_by_id


def query_date(request, name, default=None):
    text = request.query_params.get(name)
    if not text:
        return default
    try:
        day = parse_date(text)
    except ValueError:
        day = None
    if day is None:
        fail(f"{name}: choose a valid date (YYYY-MM-DD).")
    return day


def query_period(request, area):
    """?from= and ?to=, by default the last 30 production days."""
    date_to = query_date(request, "to", production_day(get_settings(area)))
    return query_date(request, "from", date_to - timedelta(days=DEFAULT_DAYS)), date_to


def records_of_period(request, area, model):
    """Receipts, issues or adjustments of ?day=, or of the period in ?from= and ?to=."""
    rows = model.objects.filter(part__product_model__area=area).select_related("part__product_model", "user")
    day = query_date(request, "day")
    if day:
        return rows.filter(day=day)
    date_from, date_to = query_period(request, area)
    return rows.filter(day__gte=date_from, day__lte=date_to)


# ---- Settings ----------------------------------------------------------------

@api_view(["GET", "PUT"])
@permission_classes([CanManage])
def area_settings(request):
    """The settings and shift table of an area, its description, and the server's clock so every screen shows the same time."""
    area = get_area(request)
    if request.method == "PUT":
        save_settings(request, area)
    settings, schedule = get_schedule(area)
    now = now_local()
    today = production_day(settings, now)
    return Response({
        "alert_hours": float(settings.alert_hours), "cutoff": settings.cutoff, "day_shift_end": settings.day_shift_end,
        "refresh_minutes": settings.refresh_minutes, "lines": settings.lines,
        "shifts": ShiftPeriodSerializer(ShiftPeriod.objects.filter(area=area), many=True).data,
        "now": now.strftime("%H:%M"), "shift": schedule.shift_of(now.strftime("%H:%M")),
        "production_day": today, "yesterday": today - timedelta(days=1),
        "area_description": area.description,
    })


def save_settings(request, area):
    data = validated(SettingsFormSerializer(data=request.data))
    shifts = data.pop("shifts")
    if "24:00" in [data["cutoff"], data["day_shift_end"], *[period["start"] for period in shifts]]:
        fail("24:00 can only be used as the end of a period.")
    if data["cutoff"] == data["day_shift_end"]:
        fail("The day shift must end at another time than the cut-off.")
    schedule = Schedule(data["cutoff"], data["day_shift_end"], shifts)
    if schedule.crosses_cutoff():
        fail(f"A shift period runs across the cut-off ({data['cutoff']}). Split it into two periods.")
    if schedule.overlaps():
        fail("A shift period overlaps another period.")
    with transaction.atomic():
        settings = get_settings(area)
        for field, value in data.items():
            setattr(settings, field, value)
        settings.save()
        ShiftPeriod.objects.filter(area=area).delete()
        ShiftPeriod.objects.bulk_create([ShiftPeriod(area=area, position=i, **period) for i, period in enumerate(shifts)])
        log_change(area, request.user, "Changed settings", detail=(
            f"alert {data['alert_hours']} h, cut-off {data['cutoff']}, day shift end {data['day_shift_end']}, "
            f"refresh {data['refresh_minutes']} min, {len(shifts)} periods, lines {', '.join(data['lines'])}"))


# ---- Models and parts ----------------------------------------------------------

# Deleted in this order: a receipt may point to a plan line.
RECORD_TYPES = (("receipts", Receipt), ("issues", Issue), ("plan_lines", PlanLine), ("adjustments", StockAdjustment))


def records_of(parts_to_delete):
    """What deleting these parts would also delete: per part and in total, by record type."""
    ids = [part.pk for part in parts_to_delete]
    counts = {part.pk: {name: 0 for name, _ in RECORD_TYPES} for part in parts_to_delete}
    for name, record_type in RECORD_TYPES:
        for row in record_type.objects.filter(part_id__in=ids).values("part_id").annotate(n=Count("id")):
            counts[row["part_id"]][name] = row["n"]
    rows = [{"id": part.pk, "pn": part.pn, "description": part.description, **counts[part.pk]} for part in parts_to_delete]
    total = {name: sum(row[name] for row in rows) for name, _ in RECORD_TYPES}
    return {"parts": rows, "total": total}


def delete_with_photos(request, obj, parts_to_delete):
    """Delete a model or part, then its photo files.

    With ?with_records=1 its receipts, issues, plan lines and adjustments go first: the whole stock history
    of those parts. Without it, a part that has records is refused.
    """
    photos = [part.image for part in parts_to_delete if part.image]
    deleted = None
    with transaction.atomic():
        if request.query_params.get("with_records") == "1":
            ids = [part.pk for part in lock_parts([part.pk for part in parts_to_delete])]
            deleted = records_of(parts_to_delete)["total"]
            for _, record_type in RECORD_TYPES:
                record_type.objects.filter(part_id__in=ids).delete()
        try:
            obj.delete()
        except ProtectedError:
            fail("Cannot delete: it already has plan lines, receipts, issues or adjustments.")
    for photo in photos:
        photo.storage.delete(photo.name)
    if not deleted or not any(deleted.values()):
        return ""
    return "with " + ", ".join(f"{n} {name.replace('_', ' ')}" for name, n in deleted.items() if n)


@api_view(["GET", "POST"])
@permission_classes([CanManage])
def models(request):
    area = get_area(request)
    if request.method == "GET":
        return Response(ProductModelSerializer(ProductModel.objects.filter(area=area), many=True).data)
    serializer = ProductModelSerializer(data=request.data)
    name = validated(serializer)["name"]
    if ProductModel.objects.filter(area=area, name=name).exists():
        fail(f"There is already a model called {name}.")
    model = serializer.save(area=area)
    log_change(area, request.user, "Added model", model_name=name, detail=f"units per hour {model.units_per_hour or 'not set'}")
    return Response(serializer.data, status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
@permission_classes([CanManage])
def model_detail(request, pk):
    model = get_object_or_404(ProductModel.objects.select_related("area"), pk=pk, area__in=get_areas(request))
    if request.method == "DELETE":
        detail = delete_with_photos(request, model, list(model.parts.all()))
        log_change(model.area, request.user, "Deleted model", model_name=model.name, detail=detail)
        return Response(status=status.HTTP_204_NO_CONTENT)
    serializer = ProductModelSerializer(model, data=request.data, partial=True)
    name = validated(serializer).get("name", model.name)
    if ProductModel.objects.filter(area=model.area, name=name).exclude(pk=pk).exists():
        fail(f"There is already a model called {name}.")
    serializer.save()
    log_change(model.area, request.user, "Edited model", model_name=name,
               detail=f"units per hour {model.units_per_hour or 'not set'}")
    return Response(serializer.data)


@api_view(["GET"])
@permission_classes([CanManage])
def model_delete_preview(request, pk):
    model = get_object_or_404(ProductModel, pk=pk, area__in=get_areas(request))
    return Response(records_of(list(model.parts.all())))


@api_view(["GET", "POST"])
@permission_classes([CanManage])
def parts(request):
    """GET ?model=<id>: the parts of a model with their stock. POST {model, pn, ...}: add a part."""
    area = get_area(request)
    model = model_in_area(area, request.query_params.get("model") or request.data.get("model"))
    if request.method == "GET":
        rows = list(model.parts.all())
        stock = stock_by_part([part.pk for part in rows])
        return Response([{**PartSerializer(part).data, "stock": stock[part.pk]} for part in rows])
    serializer = PartSerializer(data=request.data)
    pn = validated(serializer)["pn"]
    if model.parts.filter(pn=pn).exists():
        fail(f"{model.name} already has P/N {pn}.")
    part = serializer.save(product_model=model, position=model.parts.count())
    log_change(area, request.user, "Added part", part=part, detail=f"QPA {part.qpa}, {part.issue_type}")
    return Response(serializer.data, status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
@permission_classes([CanManage])
def part_detail(request, pk):
    part = get_part(request, pk)
    model = part.product_model
    if request.method == "DELETE":
        detail = delete_with_photos(request, part, [part])
        log_change(model.area, request.user, "Deleted part", part=part, detail=detail)
        return Response(status=status.HTTP_204_NO_CONTENT)
    serializer = PartSerializer(part, data=request.data, partial=True)
    pn = validated(serializer).get("pn", part.pn)
    if model.parts.filter(pn=pn).exclude(pk=pk).exists():
        fail(f"{model.name} already has P/N {pn}.")
    serializer.save()
    log_change(model.area, request.user, "Edited part", part=part,
               detail=f"QPA {part.qpa}, {part.issue_type}, {part.qty_per_pallet} per pallet")
    return Response(serializer.data)


def photo_extension(upload):
    """The file extension of a real JPEG, PNG or WebP photo. The content is checked, not the file name."""
    if upload is None:
        fail("Choose a photo.")
    if upload.size > MAX_IMAGE_BYTES:
        fail("The photo is larger than 5 MB.")
    try:
        with Image.open(upload) as image:
            image_format = image.format
            image.verify()
    except Exception:  # Pillow raises many kinds of errors for files it cannot read
        fail("This file is not a photo that can be opened.")
    if image_format not in IMAGE_EXTENSIONS:
        fail("Use a JPEG, PNG or WebP photo.")
    return IMAGE_EXTENSIONS[image_format]


@api_view(["GET"])
@permission_classes([CanManage])
def part_delete_preview(request, pk):
    return Response(records_of([get_part(request, pk)]))


@api_view(["GET", "POST", "DELETE"])
@permission_classes([CanManage])
def part_image(request, pk):
    """Photos are only served here, after checking the member's area. media/ itself is not public."""
    part = get_part(request, pk)
    if request.method == "GET":
        if not part.image or not part.image.storage.exists(part.image.name):
            raise Http404
        response = FileResponse(part.image.open("rb"), content_type=CONTENT_TYPES[Path(part.image.name).suffix])
        response["Cache-Control"] = "private, max-age=86400"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    old_name, storage = part.image.name, part.image.storage
    if request.method == "POST":
        upload = request.FILES.get("file")
        extension = photo_extension(upload)
        upload.seek(0)
        part.image.save(f"{part.pk}-{uuid.uuid4().hex[:12]}{extension}", upload)
        detail = "photo saved"
    else:
        part.image = None
        part.save()
        detail = "photo removed"
    if old_name:
        storage.delete(old_name)
    log_change(part.product_model.area, request.user, "Edited part", part=part, detail=detail)
    return Response({"image": image_version(part)})


# ---- Daily plan ----------------------------------------------------------------

@api_view(["GET", "POST"])
@permission_classes([CanPlan])
def plan(request):
    """GET: plan lines from 30 days ago onwards. POST: save the plan of one model for one day."""
    area = get_area(request)
    if request.method == "GET":
        first_day = production_day(get_settings(area)) - timedelta(days=DEFAULT_DAYS)
        lines = PlanLine.objects.filter(part__product_model__area=area, day__gte=first_day)
        lines = lines.select_related("part__product_model", "created_by").prefetch_related("receipts")
        return Response(PlanLineSerializer(lines, many=True).data)

    data = validated(PlanFormSerializer(data=request.data))
    model = model_in_area(area, data["model"])
    parts_by_id = parts_of_items(model, [item["part"] for item in data["items"]])
    with transaction.atomic():
        lock_parts(parts_by_id)
        for item in data["items"]:
            part, qty = parts_by_id[item["part"]], item["qty"]
            line, created = PlanLine.objects.get_or_create(
                day=data["date"], part=part, defaults={"qty": qty, "created_by": request.user})
            if not created and line.qty != qty:
                log_change(area, request.user, "Edited plan", f"PL-{line.pk}", part, detail=f"{line.day}: qty {line.qty} to {qty}")
                line.qty = qty
                line.save()
    return Response({"saved": len(data["items"])}, status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
@permission_classes([CanManage])
def plan_detail(request, pk):
    line = get_record(request, PlanLine, pk)
    area, ref, old_qty = line.part.product_model.area, f"PL-{pk}", line.qty
    if request.method == "DELETE":
        try:
            line.delete()
        except ProtectedError:
            fail("Cannot delete: this plan line has receipts. Delete the receipts first.")
        log_change(area, request.user, "Deleted plan", ref, line.part, detail=f"{line.day}: qty {old_qty}")
        return Response(status=status.HTTP_204_NO_CONTENT)
    serializer = PlanLineSerializer(line, data=request.data, partial=True)
    validated(serializer)
    serializer.save()
    log_change(area, request.user, "Edited plan", ref, line.part, detail=f"{line.day}: qty {old_qty} to {line.qty}")
    return Response(serializer.data)


# ---- Receiving -------------------------------------------------------------------

@api_view(["GET"])
@permission_classes([CanRead])
def receiving_sheet(request):
    """Every part of ?model= with what was planned and received for the plan of ?date=.
    `planned` is null for parts that are not in the plan."""
    area = get_area(request)
    model = model_in_area(area, request.query_params.get("model"))
    day = query_date(request, "date", production_day(get_settings(area)))
    lines = PlanLine.objects.filter(part__product_model=model, day=day).prefetch_related("receipts")
    line_of = {line.part_id: line for line in lines}
    rows = []
    for part in model.parts.all():
        line = line_of.get(part.pk)
        rows.append({
            "part": part.pk, "pn": part.pn, "description": part.description, "image": image_version(part),
            "planned": line.qty if line else None,
            "received": sum(receipt.qty for receipt in line.receipts.all()) if line else 0,
        })
    return Response(rows)


@api_view(["GET", "POST"])
@permission_classes([CanRecord])
def receipts(request):
    area = get_area(request)
    if request.method == "GET":
        return Response(ReceiptSerializer(records_of_period(request, area, Receipt), many=True).data)

    data = validated(ReceiptFormSerializer(data=request.data))
    model = model_in_area(area, data["model"])
    parts_by_id = parts_of_items(model, [item["part"] for item in data["items"]])
    day, time = entry_day_and_time(get_settings(area), data.get("day"), data["time"])
    with transaction.atomic():
        lock_parts(parts_by_id)
        line_of = {line.part_id: line for line in PlanLine.objects.filter(day=data["plan_date"], part__in=parts_by_id)}
        for item in data["items"]:
            line = line_of.get(item["part"])
            Receipt.objects.create(part_id=item["part"], plan_line=line, plan_day=data["plan_date"], qty=item["qty"],
                                   day=day, time=time, unplanned=line is None, remark=data["remark"], user=request.user)
    return Response({"saved": len(data["items"]), "day": day, "time": time}, status=status.HTTP_201_CREATED)


def change_record(request, pk, model, serializer_class, name, prefix):
    """PATCH or DELETE one receipt or issue, as long as the stock does not become negative."""
    with transaction.atomic():
        lock_parts([get_record(request, model, pk).part_id])
        record = get_record(request, model, pk)  # read again: it may have changed while waiting for the lock
        part, area, ref = record.part, record.part.product_model.area, f"{prefix}-{pk}"
        before = f"qty {record.qty}, time {record.time}"

        if request.method == "DELETE":
            record.delete()
            check_not_negative(part)
            log_change(area, request.user, f"Deleted {name}", ref, part, detail=before)
            return Response(status=status.HTTP_204_NO_CONTENT)

        settings = get_settings(area)
        serializer = serializer_class(record, data=request.data, partial=True)
        data = validated(serializer)
        if data.get("time", record.time) != record.time:
            check_time(settings, record.day, data["time"])
        if "line" in data and data["line"] not in [record.line, *settings.lines]:
            fail("Choose a production line.")
        serializer.save()
        check_not_negative(part)
        log_change(area, request.user, f"Edited {name}", ref, part, detail=f"{before} to qty {record.qty}, time {record.time}")
        return Response(serializer.data)


@api_view(["PATCH", "DELETE"])
@permission_classes([CanManage])
def receipt_detail(request, pk):
    return change_record(request, pk, Receipt, ReceiptSerializer, "receiving", "RC")


# ---- Issue to the main line ------------------------------------------------------

def issue_rows(parts_to_issue, issue_type, count):
    """What each part needs for this number of pallets or units, and whether the stock covers it."""
    stock = stock_by_part([part.pk for part in parts_to_issue])
    rows = []
    for part in parts_to_issue:
        qty = pieces_for(issue_type, count, part.qty_per_pallet, part.qpa)
        rows.append({"part": part.pk, "pn": part.pn, "description": part.description, "image": image_version(part),
                     "qty": qty, "stock": stock[part.pk], "ok": stock[part.pk] >= qty})
    return rows


@api_view(["GET"])
@permission_classes([CanRead])
def issue_preview(request):
    """?model=&issue_type=&count=: the quantities to issue, before saving."""
    area = get_area(request)
    data = validated(IssuePreviewSerializer(data=request.query_params))
    model = model_in_area(area, data["model"])
    return Response(issue_rows(model.parts.filter(issue_type=data["issue_type"]), data["issue_type"], data["count"]))


@api_view(["GET", "POST"])
@permission_classes([CanRecord])
def issues(request):
    area = get_area(request)
    if request.method == "GET":
        return Response(IssueSerializer(records_of_period(request, area, Issue), many=True).data)

    data = validated(IssueFormSerializer(data=request.data))
    model = model_in_area(area, data["model"])
    settings = get_settings(area)
    if data["line"] not in settings.lines:
        fail("Choose a production line.")
    parts_by_id = parts_of_items(model, data["part_ids"])
    day, time = entry_day_and_time(settings, data.get("day"), data["time"])
    with transaction.atomic():
        locked_parts = lock_parts(parts_by_id)
        if any(part.issue_type != data["issue_type"] for part in locked_parts):
            fail(f"A chosen part is not issued by {data['issue_type'].lower()}.")
        rows = issue_rows(locked_parts, data["issue_type"], data["count"])
        short = [f"{row['pn']} (need {row['qty']}, have {row['stock']})" for row in rows if not row["ok"]]
        if short:
            fail("Not enough stock: " + ", ".join(short))
        for row in rows:
            Issue.objects.create(part_id=row["part"], qty=row["qty"], line=data["line"], day=day, time=time,
                                 issue_type=data["issue_type"], count=data["count"], user=request.user)
    return Response({"saved": len(rows), "day": day, "time": time}, status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
@permission_classes([CanManage])
def issue_detail(request, pk):
    return change_record(request, pk, Issue, IssueSerializer, "issue", "IS")


# ---- Stock adjustment --------------------------------------------------------------

@api_view(["GET", "POST"])
@permission_classes([CanPlan])
def adjustments(request):
    """POST {model, reason, note, items: [{part, counted, expected}]}: set the stock to what was counted."""
    area = get_area(request)
    if request.method == "GET":
        return Response(StockAdjustmentSerializer(records_of_period(request, area, StockAdjustment), many=True).data)

    data = validated(AdjustmentFormSerializer(data=request.data))
    model = model_in_area(area, data["model"])
    parts_by_id = parts_of_items(model, [item["part"] for item in data["items"]])
    day, time = entry_day_and_time(get_settings(area), None, "")
    saved = 0
    with transaction.atomic():
        lock_parts(parts_by_id)
        stock = stock_by_part(parts_by_id)
        changed = [f"{parts_by_id[item['part']].pn} (now {stock[item['part']]})"
                   for item in data["items"] if item["expected"] != stock[item["part"]]]
        if changed:
            fail("The stock changed while you were counting. Check and save again: " + ", ".join(changed))
        for item in data["items"]:
            before, counted = stock[item["part"]], item["counted"]
            if counted != before:
                StockAdjustment.objects.create(
                    part_id=item["part"], system_qty=before, counted_qty=counted, difference=counted - before,
                    reason=data["reason"], note=data["note"], day=day, time=time, user=request.user)
                saved += 1
    if not saved:
        fail("Nothing to adjust: the counted quantities match the system.")
    return Response({"saved": saved}, status=status.HTTP_201_CREATED)


# ---- Dashboard, history and Excel --------------------------------------------------

@api_view(["GET"])
@permission_classes([CanRead])
def dashboard(request):
    return Response(dashboard_data(get_area(request)))


@api_view(["GET"])
@permission_classes([CanRead])
def history(request):
    area = get_area(request)
    date_from, date_to = query_period(request, area)
    return Response({"from": date_from, "to": date_to, "rows": history_rows(area, date_from, date_to)})


@api_view(["GET"])
@permission_classes([CanRead])
def export(request):
    area = get_area(request)
    date_from, date_to = query_period(request, area)
    response = HttpResponse(build_workbook(area, date_from, date_to),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="JIT-{area.name}-{date_to}.xlsx"'
    return response
