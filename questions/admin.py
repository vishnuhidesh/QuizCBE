from django.contrib import admin
from .models import AnswerOption, Question


class AnswerOptionInline(admin.TabularInline):
    model = AnswerOption
    extra = 2


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ["text_short", "question_type", "quiz", "marks", "time_limit_seconds", "is_bank_question"]
    list_filter = ["question_type", "difficulty", "is_bank_question"]
    search_fields = ["text"]
    inlines = [AnswerOptionInline]

    def text_short(self, obj):
        return obj.text[:60]
