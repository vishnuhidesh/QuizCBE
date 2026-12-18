from django.urls import path
from . import views

app_name = "questions"

urlpatterns = [
    path("bank/", views.question_bank_view, name="bank"),
    path("create/", views.question_create_view, name="create_bank"),
    path("quiz/<int:quiz_id>/create/", views.question_create_view, name="create_for_quiz"),
    path("<int:question_id>/edit/", views.question_edit_view, name="edit"),
    path("<int:question_id>/delete/", views.question_delete_view, name="delete"),
    path("quiz/<int:quiz_id>/add-from-bank/", views.add_from_bank_view, name="add_from_bank"),
    path("import/", views.bulk_import_view, name="bulk_import_bank"),
    path("quiz/<int:quiz_id>/import/", views.bulk_import_view, name="bulk_import_quiz"),
    path("import-template/", views.download_import_template_view, name="import_template"),
]
