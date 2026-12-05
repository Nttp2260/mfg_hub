from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/accounts/", include("apps.accounts.urls")),
    path("api/executive_mfg_dashboard/", include("apps.executive_mfg_dashboard.urls")),
]
