from django.urls import path

from . import views

urlpatterns = [
    path("uploads", views.uploads),
    path("uploads/<uuid:pk>", views.upload_detail),
    path("uploads/<uuid:pk>/tables", views.upload_tables),
    path("uploads/<uuid:pk>/file", views.upload_file),
]
