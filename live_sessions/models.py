import uuid
from django.conf import settings
from django.db import models
from core.models import TimeStampedModel
from questions.models import Question
from quizzes.models import Quiz, generate_join_code


class QuizSession(TimeStampedModel):
    class Status(models.TextChoices):
        WAITING = "WAITING", "Waiting Room"
        ACTIVE = "ACTIVE", "Live / Active"
        PAUSED = "PAUSED", "Paused"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="sessions")
    host = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="hosted_sessions",
    )
    session_code = models.CharField(max_length=12, unique=True, db_index=True, blank=True)
    title = models.CharField(max_length=200, blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.WAITING, db_index=True)

    question_order_ids = models.JSONField(default=list, blank=True)
    current_question_index = models.IntegerField(default=-1)
    current_question_started_at = models.DateTimeField(null=True, blank=True)
    current_question_deadline_at = models.DateTimeField(null=True, blank=True)
    paused_remaining_seconds = models.IntegerField(null=True, blank=True)

    is_answer_revealed = models.BooleanField(default=False)
    reveal_between_questions = models.BooleanField(default=True)
    auto_advance = models.BooleanField(default=False)
    reveal_duration_seconds = models.PositiveIntegerField(default=5)
    allow_answer_change = models.BooleanField(default=False)
    is_self_paced = models.BooleanField(default=False, db_index=True)
    max_participants = models.PositiveIntegerField(null=True, blank=True)
    is_leaderboard_published = models.BooleanField(default=True)

    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["quiz", "status"]),
        ]

    def save(self, *args, **kwargs):
        if not self.session_code:
            code = generate_join_code(6)
            while QuizSession.objects.filter(session_code=code).exists():
                code = generate_join_code(6)
            self.session_code = code
        if not self.title and self.quiz_id:
            self.title = self.quiz.title
        super().save(*args, **kwargs)

    @property
    def total_questions_count(self) -> int:
        return len(self.question_order_ids or [])

    def get_current_question(self):
        ids = self.question_order_ids or []
        if 0 <= self.current_question_index < len(ids):
            return Question.objects.prefetch_related("options").filter(pk=ids[self.current_question_index]).first()
        return None

    def __str__(self):
        return f"{self.title or self.quiz.title} [{self.session_code}] ({self.status})"


class SessionParticipant(models.Model):
    session = models.ForeignKey(QuizSession, on_delete=models.CASCADE, related_name="participants")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="session_participations")

    is_connected = models.BooleanField(default=False, db_index=True)
    is_removed = models.BooleanField(default=False, db_index=True)
    score = models.DecimalField(max_digits=10, decimal_places=2, default=0, db_index=True)
    correct_count = models.PositiveIntegerField(default=0)
    incorrect_count = models.PositiveIntegerField(default=0)
    unanswered_count = models.PositiveIntegerField(default=0)
    total_response_time_ms = models.BigIntegerField(default=0, db_index=True)

    tab_switch_count = models.PositiveIntegerField(default=0)
    connection_events_count = models.PositiveIntegerField(default=0)
    active_channel_name = models.CharField(max_length=255, blank=True, default="")

    # Per-participant state for self-paced timed challenge sessions
    current_question_index = models.IntegerField(default=-1)
    current_question_started_at = models.DateTimeField(null=True, blank=True)
    current_question_deadline_at = models.DateTimeField(null=True, blank=True)

    joined_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-score", "total_response_time_ms", "joined_at"]
        constraints = [
            models.UniqueConstraint(fields=["session", "user"], name="unique_session_participant"),
        ]
        indexes = [
            models.Index(fields=["session", "-score", "total_response_time_ms"]),
            models.Index(fields=["session", "is_connected", "is_removed"]),
        ]

    def __str__(self):
        return f"{self.user.email} in {self.session.session_code}"


class QuizAttempt(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = "IN_PROGRESS", "In Progress"
        COMPLETED = "COMPLETED", "Completed"
        REMOVED = "REMOVED", "Removed"

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="attempts")
    session = models.ForeignKey(QuizSession, on_delete=models.CASCADE, null=True, blank=True, related_name="attempts")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="quiz_attempts")
    attempt_number = models.PositiveIntegerField(default=1)
    question_order_ids = models.JSONField(default=list, blank=True)
    deadline_at = models.DateTimeField(null=True, blank=True, db_index=True)
    score = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    max_possible_score = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    correct_count = models.PositiveIntegerField(default=0)
    incorrect_count = models.PositiveIntegerField(default=0)
    unanswered_count = models.PositiveIntegerField(default=0)
    time_taken_seconds = models.PositiveIntegerField(default=0)
    is_auto_submitted = models.BooleanField(default=False)
    rank = models.PositiveIntegerField(null=True, blank=True)
    passed = models.BooleanField(default=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.IN_PROGRESS, db_index=True)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]
        indexes = [
            models.Index(fields=["quiz", "user"]),
            models.Index(fields=["session", "user"]),
        ]


class SelfPacedAnswer(models.Model):
    attempt = models.ForeignKey(QuizAttempt, on_delete=models.CASCADE, related_name="self_paced_answers")
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="self_paced_answers")
    selected_option_ids = models.JSONField(default=list, blank=True)
    text_answer = models.TextField(blank=True, default="")
    is_marked_for_review = models.BooleanField(default=False)
    is_answered = models.BooleanField(default=False)
    is_correct = models.BooleanField(default=False)
    marks_awarded = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["attempt", "question"],
                name="unique_self_paced_attempt_question",
            ),
        ]
        indexes = [
            models.Index(fields=["attempt", "is_answered"]),
        ]


class ParticipantAnswer(models.Model):
    session_participant = models.ForeignKey(SessionParticipant, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="participant_answers")
    selected_option_ids = models.JSONField(default=list, blank=True)
    text_answer = models.TextField(blank=True, default="")
    is_correct = models.BooleanField(default=False)
    is_answered = models.BooleanField(default=True)
    marks_awarded = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    speed_bonus_awarded = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    response_time_ms = models.PositiveIntegerField(default=0)
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session_participant", "question"],
                name="unique_participant_question_answer",
            ),
        ]
        indexes = [
            models.Index(fields=["question", "is_correct"]),
        ]


class SessionConnectionEvent(models.Model):
    class EventType(models.TextChoices):
        CONNECTED = "CONNECTED", "Connected"
        DISCONNECTED = "DISCONNECTED", "Disconnected"
        RECONNECTED = "RECONNECTED", "Reconnected"
        TAB_HIDDEN = "TAB_HIDDEN", "Tab Visibility Hidden"
        KICKED = "KICKED", "Removed by Host"
        DUPLICATE_ATTEMPT = "DUPLICATE_ATTEMPT", "Duplicate Submission Attempt"

    session_participant = models.ForeignKey(
        SessionParticipant,
        on_delete=models.CASCADE,
        related_name="connection_logs",
    )
    event_type = models.CharField(max_length=24, choices=EventType.choices, db_index=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
