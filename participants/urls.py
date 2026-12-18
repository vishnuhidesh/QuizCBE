from django.urls import path
from . import views

app_name = "participants"

urlpatterns = [
    path("", views.participant_dashboard_view, name="dashboard"),
    path("history/", views.participant_history_view, name="history"),
]
