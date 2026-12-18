from django.conf import settings
from django.db import models
from core.models import TimeStampedModel
from quizzes.models import Quiz, QuizCategory


class Question(TimeStampedModel):
    class QuestionType(models.TextChoices):
        SINGLE_MCQ = "SINGLE_MCQ", "Single-choice MCQ"
        MULTI_MCQ = "MULTI_MCQ", "Multiple-select MCQ"
        TRUE_FALSE = "TRUE_FALSE", "True / False"
        IMAGE_BASED = "IMAGE_BASED", "Image-based Question"
        TEXT_BASED = "TEXT_BASED", "Text-based Answer"
        FILL_BLANK = "FILL_BLANK", "Fill in the Blanks"
        NUMERICAL = "NUMERICAL", "Numerical Answer"

    class Difficulty(models.TextChoices):
        EASY = "EASY", "Easy"
        MEDIUM = "MEDIUM", "Medium"
        HARD = "HARD", "Hard"
        EXPERT = "EXPERT", "Expert"

    quiz = models.ForeignKey(
        Quiz,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="quiz_questions",
    )
    category = models.ForeignKey(
        QuizCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="questions",
    )
    question_type = models.CharField(
        max_length=20,
        choices=QuestionType.choices,
        default=QuestionType.SINGLE_MCQ,
        db_index=True,
    )
    text = models.TextField()
    image = models.ImageField(upload_to="question_images/", null=True, blank=True)
    correct_answer_text = models.TextField(
        blank=True,
        default="",
        help_text="For Text, Fill-in-the-blank, or Numerical questions. Separate multiple accepted answers with '|'.",
    )
    numerical_tolerance = models.DecimalField(max_digits=10, decimal_places=4, default=0)
    explanation = models.TextField(blank=True, default="")
    marks = models.DecimalField(max_digits=6, decimal_places=2, default=10)
    negative_marks = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    time_limit_seconds = models.PositiveIntegerField(default=30)
    difficulty = models.CharField(max_length=16, choices=Difficulty.choices, default=Difficulty.MEDIUM)
    order = models.PositiveIntegerField(default=1, db_index=True)
    is_bank_question = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_questions",
    )

    class Meta:
        ordering = ["order", "id"]
        indexes = [
            models.Index(fields=["quiz", "order"]),
            models.Index(fields=["is_bank_question", "question_type"]),
        ]

    @property
    def uses_options(self) -> bool:
        if self.question_type in (
            self.QuestionType.SINGLE_MCQ,
            self.QuestionType.MULTI_MCQ,
            self.QuestionType.TRUE_FALSE,
        ):
            return True
        if self.question_type == self.QuestionType.IMAGE_BASED:
            return self.options.exists()
        return False

    def __str__(self):
        return f"[{self.get_question_type_display()}] {self.text[:60]}"


class AnswerOption(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="options")
    text = models.CharField(max_length=500)
    image = models.ImageField(upload_to="option_images/", null=True, blank=True)
    is_correct = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["order", "id"]
        indexes = [
            models.Index(fields=["question", "order"]),
        ]

    def __str__(self):
        return f"{self.text[:40]} ({'✓' if self.is_correct else '✗'})"
