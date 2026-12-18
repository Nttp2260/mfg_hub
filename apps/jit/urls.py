from django.urls import path

from . import views

urlpatterns = [
    path("settings", views.area_settings),
    path("models", views.models),
    path("models/<int:pk>", views.model_detail),
    path("models/<int:pk>/delete-preview", views.model_delete_preview),
    path("parts", views.parts),
    path("parts/<int:pk>", views.part_detail),
    path("parts/<int:pk>/delete-preview", views.part_delete_preview),
    path("parts/<int:pk>/image", views.part_image),
    path("plan", views.plan),
    path("plan/<int:pk>", views.plan_detail),
    path("receiving-sheet", views.receiving_sheet),
    path("receipts", views.receipts),
    path("receipts/<int:pk>", views.receipt_detail),
    path("issue-preview", views.issue_preview),
    path("issues", views.issues),
    path("issues/<int:pk>", views.issue_detail),
    path("adjustments", views.adjustments),
    path("dashboard", views.dashboard),
    path("history", views.history),
    path("export", views.export),
]
