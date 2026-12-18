from django.apps import AppConfig


class JitConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.jit"
    label = "jit"
    verbose_name = "JIT Inventory"
