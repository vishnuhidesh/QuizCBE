import re
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from .managers import UserManager


def validate_phone_number(value: str):
    cleaned = re.sub(r"[\s\-\(\)]", "", value or "")
    if not re.match(r"^\+?[0-9]{7,15}$", cleaned):
        raise ValidationError("Enter a valid phone number (7 to 15 digits, optional leading +).")


class User(AbstractUser):
    class Role(models.TextChoices):
        SUPER_ADMIN = "SUPER_ADMIN", "Super Administrator"
        HOST = "HOST", "Quiz Administrator / Host"
        PARTICIPANT = "PARTICIPANT", "Participant"

    username = None
    email = models.EmailField("email address", unique=True, db_index=True)
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80)
    phone_number = models.CharField(max_length=20, validators=[validate_phone_number], db_index=True)
    place = models.CharField("Place (City / Town)", max_length=120, db_index=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.PARTICIPANT, db_index=True)
    is_email_verified = models.BooleanField(default=False)
    pending_email = models.EmailField(blank=True, default="", db_index=True)
    must_change_password = models.BooleanField(default=False)
    date_joined = models.DateTimeField(auto_now_add=True, db_index=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name", "phone_number", "place"]

    objects = UserManager()

    class Meta:
        ordering = ["-date_joined"]
        indexes = [
            models.Index(fields=["role", "is_active"]),
            models.Index(fields=["place", "date_joined"]),
        ]

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def initials(self) -> str:
        f = self.first_name[:1].upper() if self.first_name else ""
        l = self.last_name[:1].upper() if self.last_name else ""
        return f"{f}{l}" or self.email[:2].upper()

    def __str__(self):
        return f"{self.full_name} ({self.email})"


class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    bio = models.TextField(blank=True, default="")
    total_quizzes_participated = models.PositiveIntegerField(default=0)
    total_score = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    highest_score = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    average_score = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    best_rank = models.PositiveIntegerField(null=True, blank=True)
    email_notifications = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Profile<{self.user.email}>"


class EmailVerificationToken(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="email_verification_tokens")
    target_email = models.EmailField(db_index=True)
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Token<{self.target_email}>"


class BlockedEmailDomain(models.Model):
    domain = models.CharField(max_length=255, unique=True, db_index=True)
    reason = models.CharField(max_length=200, blank=True, default="Disposable or blocked domain")
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["domain"]

    def save(self, *args, **kwargs):
        self.domain = (self.domain or "").strip().lower().rstrip(".")
        super().save(*args, **kwargs)
        from .disposable_domains import invalidate_dynamic_blocklist_cache
        invalidate_dynamic_blocklist_cache()

    def __str__(self):
        return self.domain
