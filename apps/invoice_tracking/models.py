from django.conf import settings
from django.db import models


class Source(models.TextChoices):
    SAP = "sap", "SAP"
    MANUAL = "manual", "Manual"


class Status(models.TextChoices):
    PENDING = "Pending", "Pending"
    HOLD = "Hold", "Hold"
    POSTPONE = "Postpone", "Postpone"
    CANCEL = "Cancel", "Cancel"
    DONE = "Done", "Done"
    NO_INVOICE = "No Invoice", "No Invoice"


# SAP columns an upload writes. Order and Excel header names match the frontend's column model.
SAP_FIELDS = [
    "mrp", "model", "invoice", "ship_mode", "plan_qty", "plan_gi", "stock", "balance", "sh_code", "plt_inv",
    "ctn_plt", "sales_order", "so_type", "delivery_order", "purchase_order", "destination", "sh_name",
    "sales_employee", "credit_blocked", "ship_point", "actual_gi",
]

EDITABLE_FIELDS = ["status", "pallet_qty", "note"]
MANUAL_FIELDS = ["mrp", "model"]


class ImportBatch(models.Model):
    """One uploaded Excel file: parsed and diffed first (pending), written to Shipment on confirm (applied)."""

    class State(models.TextChoices):
        PENDING = "pending", "Pending"
        APPLIED = "applied", "Applied"
        EXPIRED = "expired", "Expired"

    area = models.ForeignKey("accounts.ProductionArea", on_delete=models.PROTECT, related_name="+")
    file_name = models.CharField(max_length=255)
    snapshot_at = models.DateTimeField(null=True, blank=True, help_text='The "Update" cell of the file.')
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    state = models.CharField(max_length=10, choices=State.choices, default=State.PENDING, db_index=True)
    # Parsed rows and the preview diff (new, changed, conflicts, missing, warnings).
    rows = models.JSONField(default=list)
    diff = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.file_name} ({self.state})"


class Shipment(models.Model):
    # Each production area uploads its own SAP file; rows, uploads and MRP lists never mix between areas.
    area = models.ForeignKey("accounts.ProductionArea", on_delete=models.PROTECT, related_name="+")
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.SAP, db_index=True)

    # SAP columns
    mrp = models.CharField(max_length=20, blank=True, db_index=True)
    model = models.CharField(max_length=100, blank=True, db_index=True)
    invoice = models.CharField(max_length=30, blank=True)
    ship_mode = models.CharField(max_length=20, blank=True)
    plan_qty = models.IntegerField(null=True, blank=True)
    plan_gi = models.DateField(null=True, blank=True)
    stock = models.IntegerField(null=True, blank=True)
    balance = models.IntegerField(null=True, blank=True)
    sh_code = models.CharField(max_length=30, blank=True)
    plt_inv = models.IntegerField(null=True, blank=True)
    ctn_plt = models.IntegerField(null=True, blank=True)
    sales_order = models.CharField(max_length=30, blank=True)
    so_type = models.CharField(max_length=20, blank=True)
    delivery_order = models.CharField(max_length=30, null=True, blank=True)
    purchase_order = models.CharField(max_length=50, blank=True)
    destination = models.CharField(max_length=50, blank=True)
    sh_name = models.CharField(max_length=200, blank=True)
    sales_employee = models.CharField(max_length=100, blank=True)
    credit_blocked = models.CharField(max_length=10, blank=True)
    ship_point = models.CharField(max_length=20, blank=True)
    actual_gi = models.DateField(null=True, blank=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    pallet_qty = models.CharField(max_length=255, blank=True)
    note = models.TextField(blank=True)

    # False when the row was not in the latest uploaded file. Never deleted, so notes and history stay.
    is_active = models.BooleanField(default=True, db_index=True)
    # Manual rows a user deleted. Kept (not removed) so polling clients learn about the delete and history stays.
    deleted_at = models.DateTimeField(null=True, blank=True)
    last_seen_batch = models.ForeignKey(ImportBatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)  # polling: ?updated_since=
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["plan_gi", "mrp", "model", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["area", "delivery_order"],
                condition=models.Q(delivery_order__isnull=False),
                name="invoice_tracking_unique_delivery_order_per_area",
            ),
            models.CheckConstraint(
                condition=models.Q(source="manual") | models.Q(delivery_order__isnull=False),
                name="invoice_tracking_sap_row_has_delivery_order",
            ),
        ]

    def __str__(self):
        return self.delivery_order or f"manual #{self.pk} {self.model}"


class ChangeLog(models.Model):
    """One changed field. Kept 180 days (manage.py prune_invoice_changelog)."""

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="changes")
    field = models.CharField(max_length=30)
    old_value = models.TextField(blank=True)
    new_value = models.TextField(blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    batch = models.ForeignKey(ImportBatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="changes",
                              help_text="Set when the change came from an upload; empty for edits in the app.")
    at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-at"]


class Mrp(models.Model):
    """MRP controllers offered in dropdowns (tMRP of the uploaded file)."""

    area = models.ForeignKey("accounts.ProductionArea", on_delete=models.CASCADE, related_name="+")
    code = models.CharField(max_length=20)

    class Meta:
        ordering = ["code"]
        constraints = [models.UniqueConstraint(fields=["area", "code"], name="invoice_tracking_mrp_unique_per_area")]

    def __str__(self):
        return self.code
