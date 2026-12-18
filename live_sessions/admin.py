from django.contrib import admin
from .models import (
    ParticipantAnswer,
    QuizAttempt,
    QuizSession,
    SelfPacedAnswer,
    SessionConnectionEvent,
    SessionParticipant,
)


@admin.register(QuizSession)
class QuizSessionAdmin(admin.ModelAdmin):
    list_display = ["title", "session_code", "quiz", "status", "current_question_index", "created_at"]
    list_filter = ["status"]
    search_fields = ["session_code", "title"]


@admin.register(SessionParticipant)
class SessionParticipantAdmin(admin.ModelAdmin):
    list_display = ["user", "session", "score", "correct_count", "is_connected", "is_removed"]
    list_filter = ["is_connected", "is_removed"]


@admin.register(ParticipantAnswer)
class ParticipantAnswerAdmin(admin.ModelAdmin):
    list_display = ["session_participant", "question", "is_correct", "marks_awarded", "response_time_ms"]


@admin.register(QuizAttempt)
class QuizAttemptAdmin(admin.ModelAdmin):
    list_display = ["user", "quiz", "attempt_number", "score", "rank", "passed", "status"]


@admin.register(SessionConnectionEvent)
class SessionConnectionEventAdmin(admin.ModelAdmin):
    list_display = ["session_participant", "event_type", "created_at"]
    list_filter = ["event_type"]


@admin.register(SelfPacedAnswer)
class SelfPacedAnswerAdmin(admin.ModelAdmin):
    list_display = ["attempt", "question", "is_answered", "is_marked_for_review", "is_correct", "marks_awarded"]
    list_filter = ["is_answered", "is_marked_for_review", "is_correct"]
