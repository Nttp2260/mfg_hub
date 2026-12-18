"""The numbers of the dashboard: hours left per part and per model, alerts and today's plan."""
import math
from datetime import timedelta

from django.db.models import Sum

from ..calculations.production_day import get_schedule, now_local, production_day
from ..calculations.schedule import hours_left
from ..calculations.stock import stock_by_part
from ..models import Part, PlanLine, ProductModel, Receipt
from ..serializers import image_version

OUT, LOW, OK, NO_RATE = "Out of stock", "Low", "OK", "Rate not set"


def part_numbers(part, stock, to_come, alert_hours):
    """Stock, hours and status of one part. Hours are None while its model has no units per hour."""
    rate = part.product_model.units_per_hour
    use = float(rate * part.qpa) if rate else None
    hours = hours_left(stock, use) if use else None
    if stock <= 0:
        status = OUT
    elif hours is None:
        status = NO_RATE
    else:
        status = LOW if hours < alert_hours else OK
    return {
        "stock": stock, "use_per_hour": use, "status": status,
        "hours_left": round(hours, 2) if use else None,
        "hours_incl_plan": round(hours_left(stock + to_come, use), 2) if use else None,
    }


def scarcest_first(row):
    """Out of stock, then the fewest hours, then parts without a rate (fewest units first)."""
    if row["status"] == OUT:
        return 0, 0
    if row["hours_left"] is None:
        return 2, row["stock"] / row["qpa"]
    return 1, row["hours_left"]


def model_run(rows, schedule, now_offset, today, shift_hours):
    """How long a model can run: as long as its scarcest part (rows[0]). None when the model has no parts."""
    if not rows:
        return None
    scarcest = rows[0]
    hours = 0 if scarcest["status"] == OUT else scarcest["hours_left"]
    runs_out = None
    if hours is not None:
        end = schedule.end_after_work(now_offset, hours) if hours > 0 else now_offset
        if end is not None:  # None: the shift table has no work periods
            clock, days = schedule.clock_of(end)
            runs_out = {"offset": round(end, 1), "clock": clock, "date": today + timedelta(days=days),
                        "shift": schedule.shift_of(clock)}
    return {
        "hours": hours, "runs_out": runs_out, "shift_hours": shift_hours,
        "units": max(0, math.floor(min(row["stock"] / row["qpa"] for row in rows))),
        "status": scarcest["status"], "limited_by": scarcest,
    }


def build_alerts(rows, plan_lines, unplanned, alert_hours):
    alerts = []
    for row in rows:
        name = f"{row['model_name']} P/N {row['pn']}"
        if row["status"] == OUT:
            alerts.append({"level": "bad", "text": f"Out of stock: {name} ({row['description']})"})
        elif row["status"] == LOW:
            alerts.append({"level": "bad", "text": f"Low: {name} has {row['hours_left']:.1f} h left (limit {alert_hours:g} h)"})
    for line, received in plan_lines:
        if received > line.qty:
            name = f"{line.part.product_model.name} P/N {line.part.pn}"
            alerts.append({"level": "warn", "text": f"Over delivery: {name}, received {received} of {line.qty}"})
    for receipt in unplanned:
        name = f"{receipt.part.product_model.name} P/N {receipt.part.pn}"
        alerts.append({"level": "warn", "text": f"Unplanned receiving: {name}, {receipt.qty} PCS at {receipt.time}"})
    return alerts


def dashboard_data(area):
    settings, schedule = get_schedule(area)
    now = now_local()
    clock = now.strftime("%H:%M")
    now_offset = schedule.pmin(clock)
    today = production_day(settings, now)
    day1, day2 = today + timedelta(days=1), today + timedelta(days=2)
    alert_hours = float(settings.alert_hours)

    # Today's plan and receipts, and the plan of the next two days.
    plan = {(line.day, line.part_id): line.qty
            for line in PlanLine.objects.filter(part__product_model__area=area, day__in=[today, day1, day2])}
    lines_today = PlanLine.objects.filter(part__product_model__area=area, day=today)
    lines_today = lines_today.select_related("part__product_model").prefetch_related("receipts")
    plan_lines = [(line, sum(receipt.qty for receipt in line.receipts.all())) for line in lines_today]
    received_for_plan = {line.part_id: received for line, received in plan_lines}
    receipts_today = Receipt.objects.filter(part__product_model__area=area, day=today)
    received_today = {row["part"]: row["total"]
                      for row in receipts_today.order_by().values("part").annotate(total=Sum("qty"))}
    unplanned = receipts_today.filter(unplanned=True).select_related("part__product_model")

    parts = list(Part.objects.filter(product_model__area=area).select_related("product_model"))
    stock = stock_by_part([part.pk for part in parts])
    rows = []
    for part in parts:
        plan_today = plan.get((today, part.pk), 0)
        to_come = max(0, plan_today - received_for_plan.get(part.pk, 0))
        rows.append({
            "part": part.pk, "model": part.product_model_id, "model_name": part.product_model.name, "pn": part.pn,
            "description": part.description, "image": image_version(part), "qpa": float(part.qpa),
            "plan_today": plan_today, "received_today": received_today.get(part.pk, 0), "to_come": to_come,
            "plan_day1": plan.get((day1, part.pk), 0), "plan_day2": plan.get((day2, part.pk), 0),
            **part_numbers(part, stock[part.pk], to_come, alert_hours),
        })
    rows.sort(key=scarcest_first)

    shift = schedule.shift_of(clock)
    shift_hours = schedule.shift_work_minutes(shift) / 60 or 10
    models = []
    for model in ProductModel.objects.filter(area=area):
        model_rows = [row for row in rows if row["model"] == model.pk]
        models.append({
            "id": model.pk, "name": model.name,
            "units_per_hour": float(model.units_per_hour) if model.units_per_hour else None,
            "run": model_run(model_rows, schedule, now_offset, today, shift_hours),
        })

    return {
        "now": clock, "now_offset": now_offset, "production_day": today, "current_date": now.date(), "shift": shift,
        "alert_hours": alert_hours, "cutoff": settings.cutoff, "day_shift_end": settings.day_shift_end,
        "day_end_offset": schedule.pmin(settings.day_shift_end), "refresh_minutes": settings.refresh_minutes,
        "day1": day1, "day2": day2,
        "segments": [{"start": s["s"], "end": s["e"], "work": s["w"]} for s in schedule.segs()],
        "models": models, "rows": rows,
        "alerts": build_alerts(rows, plan_lines, unplanned, alert_hours),
        "plan_lines": len(plan_lines),
        "plan_lines_done": sum(1 for line, received in plan_lines if received >= line.qty),
    }
