from django.urls import path
from . import api, views

app_name = "accounts"

urlpatterns = [
    path("register/", views.register_view, name="register"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("verify-email/<str:token>/", views.verify_email_token_view, name="verify_email_token"),
    path("verify-email/<uidb64>/<token>/", views.verify_email_view, name="verify_email"),
    path("resend-verification/", views.resend_verification_view, name="resend_verification"),
    path("profile/", views.profile_view, name="profile"),
    # REST API endpoints (strict backend email validation enforced)
    path("api/register/", api.api_register_view, name="api_register"),
    path("api/resend-verification/", api.api_resend_verification_view, name="api_resend_verification"),
    path("api/profile/email/", api.api_change_email_view, name="api_change_email"),
    # Password Reset (admin-managed; email-based reset disabled)
    path("password-reset/", views.password_reset_info_view, name="password_reset"),
    path("change-password/", views.force_password_change_view, name="force_password_change"),
    # Admin User Management
    path("users/", views.user_list_view, name="user_list"),
    path("users/create/", views.user_create_view, name="user_create"),
    path("users/participants-sheet/", views.download_participants_sheet_view, name="download_participants_sheet"),
    path("users/export/<str:fmt>/", views.export_users_view, name="export_users"),
    path("users/<int:user_id>/", views.user_detail_view, name="user_detail"),
    path("users/<int:user_id>/toggle-active/", views.user_toggle_active_view, name="user_toggle_active"),
    path("users/<int:user_id>/change-role/", views.user_change_role_view, name="user_change_role"),
    path("users/<int:user_id>/reset-password/", views.user_reset_password_view, name="user_reset_password"),
    path("users/<int:user_id>/delete/", views.user_delete_view, name="user_delete"),
]
