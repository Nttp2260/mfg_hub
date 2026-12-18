from django.apps import AppConfig


class InvoiceTrackingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.invoice_tracking"
    label = "invoice_tracking"
    verbose_name = "Invoice Tracking"
