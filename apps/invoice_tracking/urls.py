from django.urls import path

from . import views

urlpatterns = [
    path("imports", views.imports),
    path("imports/<int:pk>", views.import_detail),
    path("imports/<int:pk>/confirm", views.import_confirm),
    path("shipments", views.shipments),
    path("shipments/<int:pk>", views.shipment_detail),
    path("shipments/<int:pk>/history", views.shipment_history),
    path("mrps", views.mrps),
    path("export", views.export),
]
