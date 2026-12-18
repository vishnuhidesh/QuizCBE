from django.contrib import admin
from .models import Quiz, QuizCategory, QuizHost, QuizRegistration


@admin.register(QuizCategory)
class QuizCategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "created_at"]
    search_fields = ["name"]


@admin.register(Quiz)
class QuizAdmin(admin.ModelAdmin):
    list_display = ["title", "join_code", "quiz_mode", "is_timed", "category", "difficulty", "status", "visibility", "total_questions"]
    list_filter = ["quiz_mode", "is_timed", "status", "visibility", "difficulty", "category"]
    search_fields = ["title", "join_code"]


@admin.register(QuizHost)
class QuizHostAdmin(admin.ModelAdmin):
    list_display = ["quiz", "user", "is_primary", "assigned_at"]


@admin.register(QuizRegistration)
class QuizRegistrationAdmin(admin.ModelAdmin):
    list_display = ["quiz", "user", "status", "registered_at"]
    list_filter = ["status"]
