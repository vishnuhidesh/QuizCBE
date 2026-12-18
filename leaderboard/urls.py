from django.urls import path
from . import views

app_name = "leaderboard"

urlpatterns = [
    path("global/", views.global_leaderboard_view, name="global"),
    path("session/<uuid:session_id>/", views.session_leaderboard_view, name="session_leaderboard"),
]
