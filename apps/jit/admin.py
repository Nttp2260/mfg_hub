from django.contrib import admin

from .models import AreaSetting, AuditLog, Issue, Part, PlanLine, ProductModel, Receipt, ShiftPeriod, StockAdjustment


class ReadOnlyAdmin(admin.ModelAdmin):
    """Stock records are only changed through the app, which checks the stock and keeps the history."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AreaSetting)
class AreaSettingAdmin(ReadOnlyAdmin):
    list_display = ("area", "alert_hours", "cutoff", "day_shift_end", "refresh_minutes")


@admin.register(ShiftPeriod)
class ShiftPeriodAdmin(ReadOnlyAdmin):
    list_display = ("area", "shift", "start", "end", "status")
    list_filter = ("area",)


@admin.register(ProductModel)
class ProductModelAdmin(ReadOnlyAdmin):
    list_display = ("name", "area", "units_per_hour")
    list_filter = ("area",)


@admin.register(Part)
class PartAdmin(ReadOnlyAdmin):
    list_display = ("pn", "product_model", "description", "qpa", "issue_type", "qty_per_pallet")
    list_filter = ("product_model__area", "product_model")
    search_fields = ("pn", "description")


@admin.register(PlanLine)
class PlanLineAdmin(ReadOnlyAdmin):
    list_display = ("day", "part", "qty", "created_by")
    list_filter = ("part__product_model__area",)


@admin.register(Receipt)
class ReceiptAdmin(ReadOnlyAdmin):
    list_display = ("day", "time", "part", "qty", "unplanned", "user")
    list_filter = ("part__product_model__area", "unplanned")


@admin.register(Issue)
class IssueAdmin(ReadOnlyAdmin):
    list_display = ("day", "time", "part", "qty", "line", "user")
    list_filter = ("part__product_model__area",)


@admin.register(StockAdjustment)
class StockAdjustmentAdmin(ReadOnlyAdmin):
    list_display = ("day", "time", "part", "system_qty", "counted_qty", "difference", "reason", "user")
    list_filter = ("part__product_model__area", "reason")


@admin.register(AuditLog)
class AuditLogAdmin(ReadOnlyAdmin):
    list_display = ("day", "time", "area", "kind", "ref", "model_name", "pn", "detail", "user")
    list_filter = ("area", "kind")
