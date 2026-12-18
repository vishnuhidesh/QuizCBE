import hashlib
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .models import EmailVerificationToken, User

logger = logging.getLogger(__name__)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def issue_verification_token(user: User, target_email: str | None = None) -> str:
    """Create a fresh cryptographically secure token and invalidate prior unused tokens for this user."""
    email_to_verify = (target_email or user.email).strip().lower()
    raw_token = secrets.token_urlsafe(32)
    expiry_hours = getattr(settings, "EMAIL_VERIFICATION_EXPIRY_HOURS", 24)
    now = timezone.now()

    with transaction.atomic():
        EmailVerificationToken.objects.filter(
            user=user,
            used_at__isnull=True,
        ).update(used_at=now)
        EmailVerificationToken.objects.create(
            user=user,
            target_email=email_to_verify,
            token_hash=_hash_token(raw_token),
            expires_at=now + timedelta(hours=expiry_hours),
        )
    return raw_token


def build_verification_url(raw_token: str, request=None) -> str:
    path = reverse("accounts:verify_email_token", kwargs={"token": raw_token})
    base_url = (
        request.build_absolute_uri("/")[:-1]
        if request
        else getattr(settings, "SITE_URL", "http://localhost").rstrip("/")
    )
    return f"{base_url}{path}"


def send_verification_email(user: User, request=None, target_email: str | None = None) -> bool:
    recipient = (target_email or user.email).strip().lower()
    raw_token = issue_verification_token(user, target_email=recipient)
    verify_url = build_verification_url(raw_token, request=request)
    expiry_hours = getattr(settings, "EMAIL_VERIFICATION_EXPIRY_HOURS", 24)

    subject = "Verify your Offenso QuizPulse account"
    body = render_to_string(
        "accounts/emails/verify_email.txt",
        {
            "user": user,
            "verify_url": verify_url,
            "target_email": recipient,
            "expiry_hours": expiry_hours,
        },
    )
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [recipient], fail_silently=False)
        return True
    except Exception as exc:
        logger.warning("Failed to send verification email to %s: %s", recipient, exc)
        return False


def consume_verification_token(raw_token: str) -> tuple[User | None, str | None]:
    """
    Validate and consume a verification token atomically.
    Returns (user, error_message).
    """
    if not raw_token:
        return None, "Invalid verification token."

    token_hash = _hash_token(raw_token.strip())
    now = timezone.now()

    with transaction.atomic():
        token_obj = (
            EmailVerificationToken.objects.select_for_update()
            .select_related("user")
            .filter(token_hash=token_hash)
            .first()
        )
        if not token_obj:
            return None, "The verification link is invalid or does not exist."
        if token_obj.used_at is not None:
            return None, "This verification link has already been used."
        if token_obj.expires_at < now:
            return None, "This verification link has expired. Please request a new one."

        user = User.objects.select_for_update().get(pk=token_obj.user_id)
        target_email = token_obj.target_email.strip().lower()

        if target_email != user.email.lower():
            if User.objects.filter(email__iexact=target_email).exclude(pk=user.pk).exists():
                return None, "This email address is already registered to another account."
            user.email = target_email
            user.pending_email = ""
        elif user.pending_email.lower() == target_email:
            user.pending_email = ""

        user.is_email_verified = True
        user.save(update_fields=["email", "pending_email", "is_email_verified"])

        token_obj.used_at = now
        token_obj.save(update_fields=["used_at"])
        return user, None
