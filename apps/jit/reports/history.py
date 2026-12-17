"""History: every receipt, issue, adjustment and change, with the stock that remained after each entry."""
from ..calculations.production_day import get_schedule, get_settings, now_local, production_day
from ..calculations.stock import stock_by_part
from ..models import AuditLog, Issue, Part, Receipt, StockAdjustment


def log_change(area, user, kind, ref="", part=None, model_name="", detail=""):
    """Write one line of change history (edits, deletions, settings)."""
    now = now_local()
    AuditLog.objects.create(
        area=area, user=user, kind=kind, ref=ref, detail=detail[:300],
        model_name=part.product_model.name if part else model_name, pn=part.pn if part else "",
        day=production_day(get_settings(area), now), time=now.strftime("%H:%M"),
    )


def stock_moves(area, days):
    """(record, kind, reference, signed quantity, detail) of every receipt, issue and adjustment in the period."""
    def records(model):
        return model.objects.filter(part__product_model__area=area, **days).select_related("part__product_model", "user")

    moves = []
    for r in records(Receipt):
        detail = "Unplanned" if r.unplanned else f"Plan {r.plan_day}"
        moves.append((r, "Receiving", f"RC-{r.pk}", r.qty, f"{detail}. {r.remark}" if r.remark else detail))
    for i in records(Issue):
        moves.append((i, "Issue", f"IS-{i.pk}", -i.qty, f"{i.line}, {i.count} {i.issue_type.lower()}(s)"))
    for a in records(StockAdjustment):
        detail = f"{a.get_reason_display()}: {a.system_qty} to {a.counted_qty}"
        moves.append((a, "Adjustment", f"AD-{a.pk}", a.difference, f"{detail}. {a.note}" if a.note else detail))
    return moves


def history_rows(area, date_from, date_to):
    """Entries from date_from to date_to (production days, both included), newest first."""
    _, schedule = get_schedule(area)
    days = {"day__gte": date_from, "day__lte": date_to}

    def when(record):
        return record.day, schedule.pmin(record.time), record.created_at

    # Start from the stock before the period, then add the entries oldest first.
    part_ids = Part.objects.filter(product_model__area=area).values_list("pk", flat=True)
    stock = stock_by_part(part_ids, before_day=date_from)
    rows = []
    for record, kind, ref, change, detail in sorted(stock_moves(area, days), key=lambda move: when(move[0])):
        part = record.part
        stock[part.pk] += change
        rows.append((when(record), {
            "day": record.day, "time": record.time, "kind": kind, "ref": ref, "model_name": part.product_model.name,
            "pn": part.pn, "qty": change, "remain": stock[part.pk], "detail": detail, "username": record.user.username,
        }))
    for log in AuditLog.objects.filter(area=area, **days).select_related("user"):
        rows.append((when(log), {
            "day": log.day, "time": log.time, "kind": log.kind, "ref": log.ref, "model_name": log.model_name,
            "pn": log.pn, "qty": None, "remain": None, "detail": log.detail, "username": log.user.username,
        }))
    rows.sort(key=lambda row: row[0])
    return [row for _, row in reversed(rows)]
