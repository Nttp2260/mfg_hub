from django.contrib import admin

from .models import Upload


@admin.register(Upload)
class UploadAdmin(admin.ModelAdmin):
    list_display = ("file_name", "area", "month", "as_of", "pinned", "uploaded_by", "uploaded_at")
    list_filter = ("area", "month", "pinned")
    exclude = ("tables",)
