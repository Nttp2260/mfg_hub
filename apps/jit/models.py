"""JIT material inventory. Every row belongs to one production area, directly or through its product model.

Stock is never stored: it is receipts - issues + adjustments (calculations/stock.py).
`day` is always the production day, which starts at the area's cut-off time, not at midnight.
Clock times are "HH:MM" text in factory time.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from .calculations.schedule import is_time


def validate_time(value):
    if not is_time(value, allow_24=True):
        raise ValidationError("Use 24-hour HH:MM, for example 14:30.")


def default_lines():
    return ["Main Line 1", "Main Line 2"]


class AreaSetting(models.Model):
    """The conditions of one production area. Created with these defaults when the area is first used."""

    area = models.OneToOneField("accounts.ProductionArea", on_delete=models.PROTECT, related_name="+")
    alert_hours = models.DecimalField(max_digits=5, decimal_places=2, default=4)
    cutoff = models.CharField(max_length=5, default="07:40", validators=[validate_time])
    day_shift_end = models.CharField(max_length=5, default="19:50", validators=[validate_time])
    refresh_minutes = models.PositiveSmallIntegerField(default=5)
    lines = models.JSONField(default=default_lines)

    def __str__(self):
        return f"Settings of {self.area.name}"


class ShiftPeriod(models.Model):
    class Shift(models.TextChoices):
        DAY = "Day", "Day"
        NIGHT = "Night", "Night"

    class Status(models.TextChoices):
        WORK = "Work", "Work"
        BREAK = "Break", "Break"

    area = models.ForeignKey("accounts.ProductionArea", on_delete=models.PROTECT, related_name="+")
    shift = models.CharField(max_length=5, choices=Shift.choices)
    start = models.CharField(max_length=5, validators=[validate_time])
    end = models.CharField(max_length=5, validators=[validate_time])  # "24:00" is allowed
    status = models.CharField(max_length=5, choices=Status.choices)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["area", "position", "id"]


class ProductModel(models.Model):
    area = models.ForeignKey("accounts.ProductionArea", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    units_per_hour = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True,
                                         help_text="Empty until the real rate is known.")

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["area", "name"], name="jit_model_unique_per_area")]

    def __str__(self):
        return self.name


class Part(models.Model):
    class IssueType(models.TextChoices):
        PALLET = "Pallet", "Pallet"
        UNIT = "Unit", "Unit"

    product_model = models.ForeignKey(ProductModel, on_delete=models.CASCADE, related_name="parts")
    pn = models.CharField("part number", max_length=40)
    description = models.CharField(max_length=200, blank=True)
    qpa = models.DecimalField("quantity per unit", max_digits=8, decimal_places=3)
    issue_type = models.CharField(max_length=6, choices=IssueType.choices, default=IssueType.PALLET)
    qty_per_pallet = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    highlight = models.BooleanField("marked red in the source sheet", default=False)
    image = models.ImageField(upload_to="jit/parts/", null=True, blank=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["product_model__name", "position", "id"]
        constraints = [models.UniqueConstraint(fields=["product_model", "pn"], name="jit_part_unique_per_model")]

    def __str__(self):
        return f"{self.product_model.name} {self.pn}"


class PlanLine(models.Model):
    day = models.DateField()
    part = models.ForeignKey(Part, on_delete=models.PROTECT, related_name="plan_lines")
    qty = models.PositiveIntegerField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["day", "part__product_model__name", "part__position", "id"]
        constraints = [models.UniqueConstraint(fields=["day", "part"], name="jit_plan_unique_per_part_day")]


class Receipt(models.Model):
    part = models.ForeignKey(Part, on_delete=models.PROTECT, related_name="receipts")
    plan_line = models.ForeignKey(PlanLine, null=True, blank=True, on_delete=models.PROTECT, related_name="receipts")
    plan_day = models.DateField()  # the plan date chosen when receiving
    qty = models.PositiveIntegerField()
    day = models.DateField(db_index=True)
    time = models.CharField(max_length=5, validators=[validate_time])
    unplanned = models.BooleanField(default=False)
    remark = models.CharField(max_length=200, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-day", "-id"]


class Issue(models.Model):
    part = models.ForeignKey(Part, on_delete=models.PROTECT, related_name="issues")
    qty = models.PositiveIntegerField()
    line = models.CharField(max_length=60)
    day = models.DateField(db_index=True)
    time = models.CharField(max_length=5, validators=[validate_time])
    issue_type = models.CharField(max_length=6, choices=Part.IssueType.choices)
    count = models.PositiveIntegerField(help_text="Pallets or units entered by the operator.")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-day", "-id"]


class StockAdjustment(models.Model):
    """Corrects the stock to what was really counted. Never edited: a mistake is corrected by a new adjustment."""

    class Reason(models.TextChoices):
        OPENING = "opening", "Opening stock"
        COUNT = "count", "Stock count"
        DAMAGED = "damaged", "Damaged"
        LOST = "lost", "Lost"
        RETURNED = "returned", "Returned from line"
        OTHER = "other", "Other"

    part = models.ForeignKey(Part, on_delete=models.PROTECT, related_name="adjustments")
    system_qty = models.IntegerField(help_text="Stock in the system before the adjustment.")
    counted_qty = models.PositiveIntegerField()
    difference = models.IntegerField()
    reason = models.CharField(max_length=10, choices=Reason.choices)
    note = models.CharField(max_length=200, blank=True)
    day = models.DateField(db_index=True)
    time = models.CharField(max_length=5, validators=[validate_time])
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-day", "-id"]


class AuditLog(models.Model):
    """Edits, deletions and setting changes. Text only, so it outlives the rows it describes."""

    area = models.ForeignKey("accounts.ProductionArea", on_delete=models.PROTECT, related_name="+")
    day = models.DateField(db_index=True)
    time = models.CharField(max_length=5)
    kind = models.CharField(max_length=40)
    ref = models.CharField(max_length=60, blank=True)
    model_name = models.CharField(max_length=60, blank=True)
    pn = models.CharField(max_length=40, blank=True)
    detail = models.CharField(max_length=300, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
