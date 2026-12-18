from django.contrib import admin
from .models import LeaderboardEntry


@admin.register(LeaderboardEntry)
class LeaderboardEntryAdmin(admin.ModelAdmin):
    list_display = ["session", "rank", "user", "score", "correct_answers", "total_response_time_ms"]
    list_filter = ["session"]
