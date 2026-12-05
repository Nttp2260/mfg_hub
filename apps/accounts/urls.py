from django.urls import path

from . import app_settings, members, views

urlpatterns = [
    path("login", views.login),
    path("logout", views.logout),
    path("me", views.me),
    path("apps/<str:app>/members", members.members),
    path("apps/<str:app>/members/<int:pk>", members.member_detail),
    path("apps/<str:app>/people", members.people),
    path("apps/<str:app>/members/<int:pk>/password", app_settings.set_password),
    path("apps/<str:app>/local-members", app_settings.local_members),
    path("apps/<str:app>/areas", app_settings.areas),
    path("apps/<str:app>/areas/<int:pk>", app_settings.area_detail),
]
