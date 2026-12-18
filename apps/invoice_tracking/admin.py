from django.contrib import admin

from .models import ChangeLog, ImportBatch, Mrp, Shipment


@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    list_display = ("area", "delivery_order", "invoice", "mrp", "model", "plan_gi", "status", "source", "is_active", "updated_at")
    list_filter = ("area", "source", "status", "is_active", "mrp")
    search_fields = ("delivery_order", "invoice", "model", "sales_order")


@admin.register(ImportBatch)
class ImportBatchAdmin(admin.ModelAdmin):
    list_display = ("area", "file_name", "snapshot_at", "state", "uploaded_by", "created_at", "applied_at")
    list_filter = ("area", "state")
    exclude = ("rows", "diff")


@admin.register(ChangeLog)
class ChangeLogAdmin(admin.ModelAdmin):
    list_display = ("shipment", "field", "old_value", "new_value", "user", "batch", "at")
    list_filter = ("field",)


@admin.register(Mrp)
class MrpAdmin(admin.ModelAdmin):
    list_display = ("code", "area")
    list_filter = ("area",)
