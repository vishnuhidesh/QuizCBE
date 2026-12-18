from django.conf import settings
from django.db import models
from live_sessions.models import QuizSession, SessionParticipant


class LeaderboardEntry(models.Model):
    session = models.ForeignKey(QuizSession, on_delete=models.CASCADE, related_name="leaderboard_entries")
    participant = models.OneToOneField(
        SessionParticipant,
        on_delete=models.CASCADE,
        related_name="leaderboard_entry",
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="leaderboard_entries")
    rank = models.PositiveIntegerField(db_index=True)
    score = models.DecimalField(max_digits=10, decimal_places=2)
    correct_answers = models.PositiveIntegerField(default=0)
    incorrect_answers = models.PositiveIntegerField(default=0)
    unanswered_count = models.PositiveIntegerField(default=0)
    total_response_time_ms = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["rank", "total_response_time_ms"]
        constraints = [
            models.UniqueConstraint(fields=["session", "user"], name="unique_session_leaderboard_user"),
        ]
        indexes = [
            models.Index(fields=["session", "rank"]),
        ]

    @property
    def response_time_seconds(self) -> float:
        return round(self.total_response_time_ms / 1000.0, 2)

    def __str__(self):
        return f"#{self.rank} {self.user.full_name} ({self.score})"
