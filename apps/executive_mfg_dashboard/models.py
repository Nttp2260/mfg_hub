import uuid

from django.db import models


def upload_path(instance, filename):
    return f"executive_mfg_dashboard/uploads/{instance.area.name}/{instance.month}/{instance.id}_{filename}"


class Upload(models.Model):
    """One uploaded Rolling Estimation workbook (EMD Portal) of one production area. Uploads are never overwritten.
    Each area has its own months, pins and default files."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    area = models.ForeignKey("accounts.ProductionArea", on_delete=models.PROTECT, related_name="uploads")
    file = models.FileField(upload_to=upload_path)
    file_name = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField(default=0)
    month = models.CharField(max_length=7, db_index=True)  # "2026-12"
    as_of = models.DateField(null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.CharField(max_length=150, blank=True)
    pinned = models.BooleanField(default=False)
    # Parsed Excel tables { tRolling: [...], tDaily: [...], ... }, as sent by the browser.
    tables = models.JSONField(default=dict)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return f"{self.month} · {self.file_name}"

    def to_api(self):
        return {
            "id": str(self.id),
            "area": self.area.name,
            "fileName": self.file_name,
            "size": self.size,
            "month": self.month,
            "asOf": self.as_of.isoformat() if self.as_of else None,
            "uploadedAt": self.uploaded_at.isoformat(),
            "uploadedBy": self.uploaded_by,
            "pinned": self.pinned,
            "rowCounts": {k: len(v) for k, v in (self.tables or {}).items() if isinstance(v, list)},
        }
