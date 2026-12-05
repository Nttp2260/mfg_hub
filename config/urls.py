from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/accounts/", include("apps.accounts.urls")),
    # Each app gets its own prefix: /api/<app>/...
    path("api/rolling/", include("apps.rolling.urls")),
]
