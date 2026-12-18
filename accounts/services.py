from django.contrib.auth.tokens import default_token_generator
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode

from .email_service import consume_verification_token, send_verification_email
from .models import User


def verify_email_token(uidb64: str, token: str):
    """Legacy uid+token fallback verification."""
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        return None
    if default_token_generator.check_token(user, token):
        if not user.is_email_verified:
            user.is_email_verified = True
            user.save(update_fields=["is_email_verified"])
        return user
    return None


def register_participant(cleaned_data: dict, request=None) -> User:
    from core.models import PlatformSettings

    require_verify = PlatformSettings.get_solo().require_email_verification
    user = User.objects.create_user(
        email=cleaned_data["email"],
        password=cleaned_data["password"],
        first_name=cleaned_data["first_name"],
        last_name=cleaned_data["last_name"],
        phone_number=cleaned_data["phone_number"],
        place=cleaned_data["place"],
        role=User.Role.PARTICIPANT,
        is_active=True,
        is_email_verified=(not require_verify),
    )
    if require_verify:
        send_verification_email(user, request=request, target_email=user.email)
    return user


__all__ = [
    "consume_verification_token",
    "register_participant",
    "send_verification_email",
    "verify_email_token",
]
