from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/accounts/", include("apps.accounts.urls")),
    path("api/emd/", include("apps.executive_mfg_dashboard.urls")),
    path("api/invoice-tracking/", include("apps.invoice_tracking.urls")),
    path("api/jit/", include("apps.jit.urls")),
]
