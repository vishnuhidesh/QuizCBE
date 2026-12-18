from django.urls import path
from . import views

app_name = "live_sessions"

urlpatterns = [
    path("launch/<int:quiz_id>/", views.create_session_view, name="create_session"),
    path("quiz/<int:quiz_id>/play/", views.timed_quiz_play_view, name="timed_play"),
    path("quiz/<int:quiz_id>/start/", views.timed_quiz_start_view, name="timed_start"),
    path("quiz/<int:quiz_id>/submit/", views.timed_quiz_submit_view, name="timed_submit"),
    path("quiz/<int:quiz_id>/advance/", views.timed_quiz_advance_view, name="timed_advance"),
    path("session/<uuid:session_id>/join/", views.join_session_view, name="join_session"),
    path("session/<uuid:session_id>/play/", views.play_session_view, name="play_session"),
    path("session/<uuid:session_id>/submit/", views.submit_answer_http_view, name="submit_answer_http"),
    path("session/<uuid:session_id>/host/", views.host_control_view, name="host_control"),
    path("session/<uuid:session_id>/host/<str:action>/", views.host_action_view, name="host_action"),
]
