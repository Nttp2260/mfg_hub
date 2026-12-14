"""Upload flow: preview (diff the file against the database) and apply (write it after the user confirms).

- New Delivery Orders are created with every column from the file.
- Known Delivery Orders get their SAP columns overwritten. Status, Pallet/QTY and Note stay as they are in the app;
  where the file holds a different value the row is listed as a conflict, and the user may pick the file's value.
- Active SAP rows missing from the file are marked inactive (never deleted).
- First upload (empty database): Status, Pallet/QTY and Note come from the file, and "No Invoice" rows become
  manual rows. Later uploads never touch manual rows.
"""
from datetime import date

from django.db import transaction
from django.utils import timezone

from .models import EDITABLE_FIELDS, SAP_FIELDS, ChangeLog, ImportBatch, Mrp, Shipment, Source, Status

STATUS_VALUES = {s.value for s in Status}
SAMPLE = 200  # most rows of each preview list sent to the browser


def db_value(shipment, field):
    value = getattr(shipment, field)
    return value.isoformat() if isinstance(value, date) else value


def same(a, b):
    return (a if a not in ("", None) else None) == (b if b not in ("", None) else None)


def file_editable(row, has):
    """Editable values the file holds, cleaned; a status the app does not know is left out."""
    out = {}
    for field in has:
        value = row.get(field, "")
        if field == "status" and value not in STATUS_VALUES:
            continue
        out[field] = value
    return out


def latest_applied():
    return ImportBatch.objects.filter(state=ImportBatch.State.APPLIED).order_by("-applied_at").first()


def build_preview(parsed):
    first_import = not Shipment.objects.exists()
    existing = {s.delivery_order: s for s in Shipment.objects.filter(source=Source.SAP)}
    has = parsed["has"]
    new, changed, conflicts, unchanged = [], [], [], 0
    in_file = set()

    for row in parsed["sap_rows"]:
        do = row["delivery_order"]
        in_file.add(do)
        shipment = existing.get(do)
        if shipment is None:
            new.append({"delivery_order": do, "invoice": row["invoice"], "model": row["model"], "plan_gi": row["plan_gi"]})
            continue
        fields = {f: [db_value(shipment, f), row[f]] for f in SAP_FIELDS if not same(db_value(shipment, f), row[f])}
        if not shipment.is_active:
            fields["is_active"] = [False, True]
        if fields:
            changed.append({"delivery_order": do, "invoice": row["invoice"], "fields": fields})
        else:
            unchanged += 1
        for field, value in file_editable(row, has).items():
            if not same(getattr(shipment, field), value):
                conflicts.append({"delivery_order": do, "invoice": row["invoice"], "field": field,
                                  "app": getattr(shipment, field), "file": value})

    missing = [{"delivery_order": s.delivery_order, "invoice": s.invoice, "model": s.model}
               for do, s in existing.items() if s.is_active and do not in in_file]

    warnings = []
    last = latest_applied()
    snapshot = parsed["snapshot_at"]
    if last and last.snapshot_at and snapshot:
        aware = timezone.make_aware(snapshot) if timezone.is_naive(snapshot) else snapshot
        if aware < last.snapshot_at:
            warnings.append(f"This file was updated {aware:%d/%m/%Y %H:%M}, older than the last applied file "
                            f"({last.snapshot_at:%d/%m/%Y %H:%M}). Confirming will overwrite newer SAP data.")
    if not snapshot:
        warnings.append('No "Update" date was found above the header row.')
    bad_status = sorted({r["status"] for r in parsed["sap_rows"] if "status" in has and r["status"] and r["status"] not in STATUS_VALUES})
    if bad_status:
        warnings.append("Unknown Status values are ignored: " + ", ".join(bad_status))

    return {
        "first_import": first_import,
        "based_on": last.pk if last else None,
        "sheet": parsed["sheet"],
        "counts": {"new": len(new), "changed": len(changed), "unchanged": unchanged, "conflicts": len(conflicts),
                   "missing": len(missing), "manual": len(parsed["manual_rows"]) if first_import else 0},
        "new": new[:SAMPLE],
        "changed": changed[:SAMPLE],
        "conflicts": conflicts,  # all of them: the user picks per row
        "missing": missing[:SAMPLE],
        "warnings": warnings,
    }


def create_batch(parsed, file_name, user):
    snapshot = parsed["snapshot_at"]
    if snapshot and timezone.is_naive(snapshot):
        snapshot = timezone.make_aware(snapshot)
    return ImportBatch.objects.create(
        file_name=file_name[:255], snapshot_at=snapshot, uploaded_by=user,
        rows={"sap": parsed["sap_rows"], "manual": parsed["manual_rows"], "has": parsed["has"], "mrp": parsed["mrp_list"]},
        diff=build_preview(parsed),
    )


class StaleBatch(Exception):
    pass


def log(shipment, field, old, new, user, batch):
    ChangeLog.objects.create(shipment=shipment, field=field, old_value="" if old is None else str(old),
                             new_value="" if new is None else str(new), user=user, batch=batch)


@transaction.atomic
def apply_batch(batch_id, user, use_file):
    """use_file: set of (delivery_order, field) conflicts where the file's value wins, or "all"."""
    batch = ImportBatch.objects.select_for_update().get(pk=batch_id)
    if batch.state != ImportBatch.State.PENDING:
        raise StaleBatch(f"This upload is already {batch.state}.")
    last = latest_applied()
    if (last.pk if last else None) != batch.diff.get("based_on") or batch.diff.get("first_import") != (not Shipment.objects.exists()):
        batch.state = ImportBatch.State.EXPIRED
        batch.save(update_fields=["state"])
        raise StaleBatch("Another file was applied after this preview was made. Upload the file again.")

    first_import = batch.diff["first_import"]
    has = batch.rows["has"]
    existing = {s.delivery_order: s for s in Shipment.objects.select_for_update().filter(source=Source.SAP)}
    in_file = set()

    for row in batch.rows["sap"]:
        do = row["delivery_order"]
        in_file.add(do)
        sap_values = {f: row[f] for f in SAP_FIELDS}
        editable = file_editable(row, has)
        shipment = existing.get(do)
        if shipment is None:
            Shipment.objects.create(source=Source.SAP, **sap_values, **editable, last_seen_batch=batch, updated_by=user)
            continue

        changes = {}
        for f in SAP_FIELDS:
            if not same(db_value(shipment, f), row[f]):
                changes[f] = (db_value(shipment, f), row[f])
        if not shipment.is_active:
            changes["is_active"] = (False, True)
        for f, value in editable.items():
            if not same(getattr(shipment, f), value) and (use_file == "all" or (do, f) in use_file):
                changes[f] = (getattr(shipment, f), value)

        if not changes:
            Shipment.objects.filter(pk=shipment.pk).update(last_seen_batch=batch)  # .update() keeps updated_at
            continue
        for f, (old, new) in changes.items():
            setattr(shipment, f, new)
            log(shipment, f, old, new, user, batch)
        shipment.last_seen_batch = batch
        shipment.updated_by = user
        shipment.save()

    for do, shipment in existing.items():
        if shipment.is_active and do not in in_file:
            shipment.is_active = False
            shipment.updated_by = user
            shipment.save()
            log(shipment, "is_active", True, False, user, batch)

    if first_import:
        for row in batch.rows["manual"]:
            Shipment.objects.create(source=Source.MANUAL, mrp=row["mrp"], model=row["model"], invoice="No Invoice",
                                    status=Status.NO_INVOICE, pallet_qty=row["pallet_qty"], note=row["note"],
                                    updated_by=user)

    mrp_list = batch.rows.get("mrp") or sorted({r["mrp"] for r in batch.rows["sap"] if r["mrp"]})
    Mrp.objects.exclude(code__in=mrp_list).delete()
    for code in mrp_list:
        Mrp.objects.get_or_create(code=code)

    batch.state = ImportBatch.State.APPLIED
    batch.applied_at = timezone.now()
    batch.rows = {}  # the data now lives in Shipment
    batch.save(update_fields=["state", "applied_at", "rows"])
    ImportBatch.objects.filter(state=ImportBatch.State.PENDING).exclude(pk=batch.pk).update(state=ImportBatch.State.EXPIRED, rows={})
    return batch
