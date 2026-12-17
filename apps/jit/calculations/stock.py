"""Stock of a part = received - issued + adjustments.

Anything that changes stock must run inside transaction.atomic() and call lock_parts() first. Two people saving
at the same moment then wait for each other, so the stock cannot go below zero.
"""
from collections import defaultdict

from django.db.models import Sum
from rest_framework.exceptions import ValidationError

from ..models import Issue, Part, Receipt, StockAdjustment


def stock_by_part(part_ids, before_day=None):
    """{part id: stock} for every given id. With `before_day`: the stock at the start of that production day."""
    stock = defaultdict(int, {part_id: 0 for part_id in part_ids})
    for model, field, sign in [(Receipt, "qty", 1), (Issue, "qty", -1), (StockAdjustment, "difference", 1)]:
        rows = model.objects.filter(part__in=list(stock))
        if before_day:
            rows = rows.filter(day__lt=before_day)
        # order_by() clears the default ordering, which would otherwise split the groups.
        for row in rows.order_by().values("part").annotate(total=Sum(field)):
            stock[row["part"]] += sign * row["total"]
    return dict(stock)


def lock_parts(part_ids):
    """Lock the part rows until the transaction ends. Always in id order, so two requests cannot block each other."""
    return list(Part.objects.select_for_update().filter(pk__in=part_ids).order_by("pk"))


def check_not_negative(part):
    """Call after changing a record: raising here cancels the whole transaction."""
    stock = stock_by_part([part.pk])[part.pk]
    if stock < 0:
        raise ValidationError({"detail": f"P/N {part.pn} would have a stock of {stock}. "
                                         "Part of this quantity has already been issued or adjusted."})
