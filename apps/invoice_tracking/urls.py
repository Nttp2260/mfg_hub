from django.urls import path

from . import views

urlpatterns = [
    path("imports", views.imports),
    path("imports/<int:pk>", views.import_detail),
    path("imports/<int:pk>/confirm", views.import_confirm),
]
