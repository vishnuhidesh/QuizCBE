from django.conf import settings
from django.db import models


class Notification(models.Model):
    class Category(models.TextChoices):
        UPCOMING_QUIZ = "UPCOMING_QUIZ", "Upcoming Quiz"
        QUIZ_STARTING = "QUIZ_STARTING", "Quiz Starting"
        QUIZ_COMPLETED = "QUIZ_COMPLETED", "Quiz Completed"
        REGISTRATION = "REGISTRATION", "Registration"
        SYSTEM = "SYSTEM", "System"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=200)
    message = models.TextField()
    category = models.CharField(max_length=24, choices=Category.choices, default=Category.SYSTEM, db_index=True)
    link_url = models.CharField(max_length=300, blank=True, default="")
    is_read = models.BooleanField(default=False, db_index=True)
    email_sent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "is_read", "created_at"]),
        ]

    def __str__(self):
        return f"{self.user.email}: {self.title}"
