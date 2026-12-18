import secrets
import string
from django.conf import settings
from django.db import models
from django.utils.text import slugify
from core.models import TimeStampedModel


def generate_join_code(length=6) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


class QuizCategory(TimeStampedModel):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True, blank=True)
    description = models.TextField(blank=True, default="")
    icon = models.CharField(max_length=50, blank=True, default="bolt")

    class Meta:
        verbose_name_plural = "Quiz Categories"
        ordering = ["name"]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Quiz(TimeStampedModel):
    class Difficulty(models.TextChoices):
        EASY = "EASY", "Easy"
        MEDIUM = "MEDIUM", "Medium"
        HARD = "HARD", "Hard"
        EXPERT = "EXPERT", "Expert"

    class Visibility(models.TextChoices):
        PUBLIC = "PUBLIC", "Public"
        PRIVATE = "PRIVATE", "Private (Invite / Code Only)"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"
        SCHEDULED = "SCHEDULED", "Scheduled"
        LIVE = "LIVE", "Live"
        COMPLETED = "COMPLETED", "Completed"
        ARCHIVED = "ARCHIVED", "Archived"

    class QuizMode(models.TextChoices):
        HOST_MANAGED = "HOST_MANAGED", "Host-Managed"
        SELF_PACED = "SELF_PACED", "Self-Paced"

    title = models.CharField(max_length=200, db_index=True)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    description = models.TextField(blank=True, default="")
    thumbnail = models.ImageField(upload_to="quiz_thumbnails/", null=True, blank=True)
    category = models.ForeignKey(
        QuizCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="quizzes",
    )
    quiz_mode = models.CharField(
        max_length=20,
        choices=QuizMode.choices,
        default=QuizMode.HOST_MANAGED,
        db_index=True,
    )
    difficulty = models.CharField(max_length=16, choices=Difficulty.choices, default=Difficulty.MEDIUM, db_index=True)
    total_questions = models.PositiveIntegerField(default=0)
    max_duration_minutes = models.PositiveIntegerField(default=30)
    is_timed = models.BooleanField(default=True)
    allow_early_submit = models.BooleanField(default=True)
    available_from = models.DateTimeField(null=True, blank=True, db_index=True)
    available_until = models.DateTimeField(null=True, blank=True, db_index=True)

    scheduled_start_time = models.DateTimeField(null=True, blank=True, db_index=True)
    registration_start_time = models.DateTimeField(null=True, blank=True)
    registration_end_time = models.DateTimeField(null=True, blank=True)
    max_participants = models.PositiveIntegerField(null=True, blank=True)

    randomize_questions = models.BooleanField(default=False)
    randomize_options = models.BooleanField(default=False)
    negative_marking_enabled = models.BooleanField(default=False)
    unanswered_penalty = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    speed_bonus_enabled = models.BooleanField(default=True)
    speed_bonus_max = models.DecimalField(max_digits=6, decimal_places=2, default=5)
    passing_score = models.DecimalField(max_digits=7, decimal_places=2, default=50)

    visibility = models.CharField(max_length=16, choices=Visibility.choices, default=Visibility.PUBLIC, db_index=True)
    join_code = models.CharField(max_length=12, unique=True, db_index=True, blank=True)
    allow_multiple_attempts = models.BooleanField(default=False)
    instant_result_publication = models.BooleanField(default=True)
    show_score_after_submit = models.BooleanField(default=True)
    show_answers_after_submit = models.BooleanField(default=True)
    release_results_manually = models.BooleanField(default=False)
    results_released = models.BooleanField(default=True)
    prevent_multiple_active_sessions = models.BooleanField(default=True)

    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PUBLISHED, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_quizzes",
    )

    class Meta:
        verbose_name_plural = "Quizzes"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "visibility", "is_active"]),
            models.Index(fields=["scheduled_start_time", "status"]),
        ]

    def save(self, *args, **kwargs):
        if not self.join_code:
            code = generate_join_code()
            while Quiz.objects.filter(join_code=code).exists():
                code = generate_join_code()
            self.join_code = code
        if not self.slug:
            base = slugify(self.title)[:180] or "quiz"
            candidate = f"{base}-{self.join_code.lower()}"
            while Quiz.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
                candidate = f"{base}-{generate_join_code(4).lower()}"
            self.slug = candidate
        super().save(*args, **kwargs)

    @property
    def question_count(self) -> int:
        return self.quiz_questions.count()

    def __str__(self):
        return f"{self.title} [{self.join_code}]"


class QuizHost(models.Model):
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="hosts")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="hosted_quizzes")
    is_primary = models.BooleanField(default=False)
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["quiz", "user"], name="unique_quiz_host"),
        ]

    def __str__(self):
        return f"{self.user.email} -> {self.quiz.title}"


class QuizRegistration(models.Model):
    class Status(models.TextChoices):
        REGISTERED = "REGISTERED", "Registered"
        CANCELLED = "CANCELLED", "Cancelled"
        ATTENDED = "ATTENDED", "Attended"

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="registrations")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="quiz_registrations")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REGISTERED)
    registered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-registered_at"]
        constraints = [
            models.UniqueConstraint(fields=["quiz", "user"], name="unique_quiz_registration"),
        ]
        indexes = [
            models.Index(fields=["quiz", "status"]),
        ]

    def __str__(self):
        return f"{self.user.email} registered for {self.quiz.join_code}"
