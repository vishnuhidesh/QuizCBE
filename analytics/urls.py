from django.urls import path
from . import views

app_name = "analytics"

urlpatterns = [
    path("admin/", views.admin_dashboard_view, name="admin_dashboard"),
    path("session/<uuid:session_id>/", views.session_report_view, name="session_report"),
    path("session/<uuid:session_id>/export/<str:fmt>/", views.export_session_results_view, name="export_session"),
    path("self-paced/<int:quiz_id>/", views.self_paced_report_view, name="self_paced_report"),
    path("self-paced/<int:quiz_id>/export/<str:fmt>/", views.export_self_paced_results_view, name="export_self_paced"),
    path("participant/", views.participant_report_view, name="my_report"),
    path("participant/<int:user_id>/", views.participant_report_view, name="participant_report"),
]
