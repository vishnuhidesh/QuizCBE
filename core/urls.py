from django.urls import path
from . import views

app_name = "core"

urlpatterns = [
    path("", views.landing_view, name="landing"),
    path("health/", views.health_view, name="health"),
    path("platform/settings/", views.platform_settings_view, name="platform_settings"),
]
