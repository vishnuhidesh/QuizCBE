from django.urls import path
from . import views

app_name = "quizzes"

urlpatterns = [
    path("browse/", views.quiz_catalog_view, name="catalog"),
    path("join-code/", views.join_by_code_view, name="join_by_code"),
    path("<int:quiz_id>/", views.quiz_public_detail_view, name="public_detail"),
    path("<int:quiz_id>/register/", views.quiz_register_view, name="register"),
    # Self-Paced Mode
    path("<int:quiz_id>/self-paced/", views.self_paced_intro_view, name="self_paced_intro"),
    path("<int:quiz_id>/self-paced/start/", views.self_paced_start_view, name="self_paced_start"),
    path("self-paced/attempt/<int:attempt_id>/", views.self_paced_exam_view, name="self_paced_exam"),
    path("self-paced/attempt/<int:attempt_id>/save/", views.self_paced_save_view, name="self_paced_save"),
    path("self-paced/attempt/<int:attempt_id>/submit/", views.self_paced_submit_view, name="self_paced_submit"),
    path("self-paced/attempt/<int:attempt_id>/result/", views.self_paced_result_view, name="self_paced_result"),
    # Admin / Host Management
    path("manage/", views.quiz_manage_list_view, name="manage_list"),
    path("manage/create/", views.quiz_create_view, name="quiz_create"),
    path("manage/<int:quiz_id>/", views.quiz_detail_manage_view, name="quiz_detail_manage"),
    path("manage/<int:quiz_id>/self-paced/release-results/", views.self_paced_release_results_view, name="self_paced_release_results"),
    path("manage/<int:quiz_id>/edit/", views.quiz_edit_view, name="quiz_edit"),
    path("manage/<int:quiz_id>/toggle-active/", views.quiz_toggle_active_view, name="quiz_toggle_active"),
    path("manage/<int:quiz_id>/delete/", views.quiz_delete_view, name="quiz_delete"),
    path("manage/<int:quiz_id>/assign-host/", views.assign_host_view, name="assign_host"),
    path("manage/<int:quiz_id>/remove-host/<int:host_id>/", views.remove_host_view, name="remove_host"),
    path("categories/", views.category_list_view, name="categories"),
    path("categories/<int:cat_id>/delete/", views.category_delete_view, name="category_delete"),
]
